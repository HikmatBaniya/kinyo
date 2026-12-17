"""Provider adapters and the subscription payment workflow."""
import base64
import hashlib
import hmac
import json
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from uuid import uuid4

import httpx
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import Plan, PlatformSettings, SubscriptionPayment, SubscriptionPaymentStatus, Tenant
from app.services import platform, redis_cache
from app.core.tenancy import bypass_rls

log = logging.getLogger("kinyo.payments")


def billing_url(tenant_id, status: str) -> str:
    cfg = get_settings()
    base = cfg.dashboard_url.rstrip("/")
    prefix = "/app" if cfg.routing_mode == "path" and not base.endswith("/app") else ""
    # /dash is a Next.js internal rewrite target, not part of the public URL.
    return f"{base}{prefix}/store/{tenant_id}/billing/result?payment={status}"


def _provider_status(s: PlatformSettings, provider: str) -> bool:
    settings = get_settings()
    if not s.payments_enabled:
        return False
    if provider == "khalti":
        return s.khalti_enabled and bool(settings.khalti_secret_key)
    return s.esewa_enabled and bool(settings.esewa_product_code and settings.esewa_secret_key)


_reachability: dict[str, tuple[float, bool]] = {}


async def _esewa_reachable() -> bool:
    """Quick check that eSewa's checkout host accepts connections (cached 60s).

    eSewa's sandbox host has had outages where it stops accepting connections
    entirely; sending a user there only strands them on a page that never loads.
    """
    import asyncio, time
    from urllib.parse import urlsplit
    url = urlsplit(get_settings().esewa_form_url)
    host, port = url.hostname or "", url.port or (443 if url.scheme == "https" else 80)
    cached = _reachability.get(host)
    if cached and time.monotonic() - cached[0] < 60:
        return cached[1]
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port, ssl=url.scheme == "https"), timeout=4)
        writer.close()
        ok = True
    except Exception as exc:
        log.warning("eSewa checkout host %s unreachable: %s", host, type(exc).__name__)
        ok = False
    _reachability[host] = (time.monotonic(), ok)
    return ok


def _amount_paisa(npr: Decimal) -> int:
    return int((npr * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _esewa_amount(value) -> Decimal:
    # eSewa formats amounts like "1,000.0" in callbacks; strip thousands separators.
    return Decimal(str(value).replace(",", "").strip()).quantize(Decimal("0.01"))


def _esewa_decode(encoded: str) -> dict:
    encoded = encoded.strip().replace(" ", "+")
    encoded += "=" * (-len(encoded) % 4)
    return json.loads(base64.b64decode(encoded, validate=True))


def _esewa_signature(secret: str, message: str) -> str:
    digest = hmac.new(secret.encode(), message.encode(), hashlib.sha256).digest()
    return base64.b64encode(digest).decode()


async def public_options(db: AsyncSession) -> dict:
    s = await platform.settings(db)
    cfg = get_settings()
    esewa_configured = s.payments_enabled and s.esewa_enabled and bool(cfg.esewa_product_code and cfg.esewa_secret_key)
    # "unreachable" lets the UI say eSewa's own server is down, not that it is switched off.
    esewa_status = ("ok" if await _esewa_reachable() else "unreachable") if esewa_configured else "disabled"
    return {"payments_enabled": s.payments_enabled,
            "providers": {"khalti": s.payments_enabled and s.khalti_enabled and bool(cfg.khalti_secret_key),
                          "esewa": esewa_status == "ok"},
            "esewa_status": esewa_status}


async def start(db: AsyncSession, tenant: Tenant, user, plan_id, provider: str) -> SubscriptionPayment:
    s = await platform.settings(db)
    cfg = get_settings()
    if not _provider_status(s, provider):
        raise HTTPException(503, "This payment method is currently unavailable")
    locked_tenant = (await db.execute(select(Tenant).where(Tenant.id == tenant.id).with_for_update()
                                      .execution_options(populate_existing=True))).scalar_one_or_none()
    if not locked_tenant:
        raise HTTPException(404, "Store not found")
    now = datetime.now(timezone.utc)
    active = (await db.execute(select(SubscriptionPayment).where(
        SubscriptionPayment.tenant_id == locked_tenant.id,
        SubscriptionPayment.status.in_((SubscriptionPaymentStatus.pending, SubscriptionPaymentStatus.verification_error)),
    ).order_by(SubscriptionPayment.created_at.desc()).with_for_update())).scalars().first()
    if active:
        same_checkout = active.plan_id == plan_id and active.provider == provider
        should_check = active.status == SubscriptionPaymentStatus.verification_error
        should_check = should_check or bool(active.expires_at and active.expires_at <= now)
        should_check = should_check or (active.provider == "esewa" and active.status == SubscriptionPaymentStatus.pending and not same_checkout)
        if should_check:
            reference = active.transaction_uuid if active.provider == "esewa" else (active.provider_ref or active.transaction_uuid)
            active = await verify(db, active.provider, reference)
            if active.status == SubscriptionPaymentStatus.paid:
                return active
            if active.status not in (SubscriptionPaymentStatus.cancelled, SubscriptionPaymentStatus.failed):
                raise HTTPException(409, "The previous payment is not confirmed as failed yet. Check its status again shortly; another checkout is blocked to prevent a duplicate charge.")
        elif same_checkout:
            return active  # safe retry: resume the exact same provider transaction
        else:
            raise HTTPException(409, "A checkout is already open for this store. Finish it or wait for provider verification before changing plan or method.")
    if provider == "esewa" and not await _esewa_reachable():
        # Fail before creating a pending record, so nothing is left blocking the store.
        raise HTTPException(503, "eSewa is not responding right now. Please try again later or use Khalti.")
    plan = await db.get(Plan, plan_id)
    if not plan or not plan.is_active or plan.is_default:
        raise HTTPException(404, "That plan cannot be purchased")
    amount = Decimal(plan.price_monthly)
    if amount <= 0:
        raise HTTPException(422, "This plan does not require payment")
    if locked_tenant.plan_id == plan.id and (locked_tenant.plan_expires_at is None or
            locked_tenant.plan_expires_at > now + timedelta(days=7)):
        raise HTTPException(409, "This store already has that plan. Renewal becomes available during the final seven days.")
    txn = f"kinyo-{uuid4().hex}"
    payment = SubscriptionPayment(tenant_id=tenant.id, user_id=user.id, plan_id=plan.id,
        plan_name=plan.name, plan_before_id=locked_tenant.plan_id, plan_expires_before=locked_tenant.plan_expires_at,
        amount=amount, provider=provider, transaction_uuid=txn,
        status=SubscriptionPaymentStatus.pending,
        expires_at=now + timedelta(minutes=30 if provider == "khalti" else 15))
    db.add(payment)
    await db.flush()
    api_base = cfg.payment_api_url.rstrip("/")
    if provider == "khalti":
        payload = {"return_url": f"{api_base}/v1/payments/khalti/return", "website_url": cfg.dashboard_url,
                   "amount": _amount_paisa(amount), "purchase_order_id": txn, "purchase_order_name": f"{plan.name} subscription"}
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                response = await client.post(f"{cfg.khalti_base_url.rstrip('/')}/epayment/initiate/",
                    json=payload, headers={"Authorization": f"Key {cfg.khalti_secret_key}", "Content-Type": "application/json"})
            response.raise_for_status()
            result = response.json()
            if not result.get("pidx") or not result.get("payment_url"):
                raise ValueError("Khalti response missing checkout reference")
        except Exception as exc:
            payment.status = SubscriptionPaymentStatus.failed
            payment.failure_reason = "Khalti checkout could not be initialized"
            payment.checkout_error = f"Khalti checkout could not be initialized ({type(exc).__name__})"
            log.warning("Khalti initiation failed: %s", type(exc).__name__)
            return payment
        payment.provider_ref = result["pidx"]
        payment.checkout_url = result["payment_url"]
        payment.provider_payload = {"expires_at": result.get("expires_at")}
        if result.get("expires_at"):
            try:
                expires_at = datetime.fromisoformat(result["expires_at"].replace("Z", "+00:00"))
                payment.expires_at = expires_at if expires_at.tzinfo else expires_at.replace(tzinfo=timezone.utc)
            except (AttributeError, TypeError, ValueError):
                pass
    else:
        form = {"amount": str(amount.quantize(Decimal("0.01"))), "tax_amount": "0",
                "total_amount": str(amount.quantize(Decimal("0.01"))), "transaction_uuid": txn,
                "product_code": cfg.esewa_product_code, "product_service_charge": "0",
                "product_delivery_charge": "0", "success_url": f"{api_base}/v1/payments/esewa/return",
                "failure_url": f"{api_base}/v1/payments/esewa/failure/{txn}",
                "signed_field_names": "total_amount,transaction_uuid,product_code"}
        form["signature"] = _esewa_signature(cfg.esewa_secret_key,
            f"total_amount={form['total_amount']},transaction_uuid={txn},product_code={cfg.esewa_product_code}")
        payment.checkout_url = cfg.esewa_form_url
        payment.provider_payload = {"form": form}
        payment.provider_ref = txn
        if not cfg.esewa_form_url.casefold().startswith("https://"):
            payment.checkout_error = "eSewa checkout is misconfigured: the form URL must use HTTPS"
    return payment


async def _verify_khalti(db: AsyncSession, payment: SubscriptionPayment, pidx: str) -> str:
    cfg = get_settings()
    async with httpx.AsyncClient(timeout=15) as client:
        response = await client.post(f"{cfg.khalti_base_url.rstrip('/')}/epayment/lookup/", json={"pidx": pidx},
            headers={"Authorization": f"Key {cfg.khalti_secret_key}", "Content-Type": "application/json"})
    response.raise_for_status()
    result = response.json()
    payment.provider_payload = {"status": result.get("status"), "fee": result.get("fee"), "refunded": result.get("refunded")}
    if result.get("pidx") != payment.provider_ref or int(result.get("total_amount", -1)) != _amount_paisa(payment.amount):
        raise ValueError("Khalti reference or amount mismatch")
    payment.provider_transaction_id = result.get("transaction_id")
    status = str(result.get("status", "")).strip().casefold()
    if status == "completed" and not result.get("refunded", False):
        return "completed"
    if status in ("pending", "initiated"):
        return "pending"
    if status in ("expired", "user canceled", "user cancelled", "refunded", "partially refunded") or result.get("refunded", False):
        return "failed"
    return "unknown"


async def _verify_esewa(db: AsyncSession, payment: SubscriptionPayment, encoded: str | None, user_returned_failure: bool = False) -> str:
    cfg = get_settings()
    if encoded:
        try:
            payload = _esewa_decode(encoded)
        except Exception as exc:
            raise ValueError("Invalid eSewa response encoding") from exc
        signed_fields = payload.get("signed_field_names", "").split(",")
        if not {"total_amount", "transaction_uuid", "product_code"}.issubset(signed_fields):
            raise ValueError("eSewa did not sign all required payment fields")
        signed_message = ",".join(f"{field}={payload.get(field, '')}" for field in signed_fields)
        expected = _esewa_signature(cfg.esewa_secret_key, signed_message)
        if not hmac.compare_digest(str(payload.get("signature", "")), expected):
            raise ValueError("Invalid eSewa response signature")
        if payload.get("transaction_uuid") != payment.transaction_uuid or payload.get("product_code") != cfg.esewa_product_code:
            raise ValueError("eSewa transaction reference mismatch")
        if _esewa_amount(payload.get("total_amount", "-1")) != payment.amount:
            raise ValueError("eSewa amount mismatch")
    params = {"product_code": cfg.esewa_product_code, "total_amount": str(payment.amount.quantize(Decimal("0.01"))),
              "transaction_uuid": payment.transaction_uuid}
    async with httpx.AsyncClient(timeout=15) as client:
        response = await client.get(cfg.esewa_status_url, params=params)
    response.raise_for_status()
    status_payload = response.json()
    payment.provider_payload = {"status": status_payload.get("status"), "ref_id": status_payload.get("ref_id")}
    payment.provider_transaction_id = status_payload.get("ref_id")
    amount_verified = _esewa_amount(status_payload.get("total_amount", "-1")) == payment.amount
    if status_payload.get("status") == "COMPLETE":
        return "completed" if (status_payload.get("transaction_uuid") == payment.transaction_uuid
                                and status_payload.get("product_code") == cfg.esewa_product_code
                                and amount_verified) else "unknown"
    if status_payload.get("status") in ("PENDING", "PROCESSING"):
        return "pending"
    if status_payload.get("status") in ("FULL_REFUND", "PARTIAL_REFUND", "CANCELED", "CANCELLED"):
        return "failed"
    if status_payload.get("status") in ("NOT_FOUND", "NOTFOUND", "FAILED", "EXPIRED"):
        # eSewa sent the user to failure_url, so a missing transaction means they cancelled.
        if user_returned_failure:
            return "failed"
        age = datetime.now(timezone.utc) - payment.created_at
        if age < timedelta(minutes=2):
            return "pending"
        return "failed"
    return "unknown"


async def verify(db: AsyncSession, provider: str, reference: str | None, encoded: str | None = None,
                 user_returned_failure: bool = False) -> SubscriptionPayment:
    if not reference:
        raise HTTPException(400, "Missing payment reference")
    ref_column = SubscriptionPayment.provider_ref if provider == "khalti" else SubscriptionPayment.transaction_uuid
    candidate = (await db.execute(select(SubscriptionPayment).where(
        SubscriptionPayment.provider == provider, ref_column == reference))).scalar_one_or_none()
    if not candidate:
        raise HTTPException(404, "Payment reference not found")
    # All checkout and callback paths lock in tenant-then-payment order to avoid deadlocks.
    async with bypass_rls(db):
        tenant = (await db.execute(select(Tenant).where(Tenant.id == candidate.tenant_id).with_for_update()
                                   .execution_options(populate_existing=True))).scalar_one_or_none()
        if not tenant:
            raise HTTPException(404, "Store no longer exists")
        payment = (await db.execute(select(SubscriptionPayment).where(
            SubscriptionPayment.id == candidate.id).with_for_update()
            .execution_options(populate_existing=True))).scalar_one_or_none()
    if not payment:
        raise HTTPException(404, "Payment reference not found")
    if payment.status in (SubscriptionPaymentStatus.paid, SubscriptionPaymentStatus.failed, SubscriptionPaymentStatus.cancelled):
        return payment
    try:
        confirmed = await (_verify_khalti(db, payment, reference) if provider == "khalti" else _verify_esewa(db, payment, encoded, user_returned_failure))
    except (httpx.HTTPError, ValueError, KeyError, TypeError, ArithmeticError) as exc:
        # Network and provider-status errors are retryable: preserve the pending lock
        # and let the tenant check again instead of quarantining the checkout forever.
        payment.status = SubscriptionPaymentStatus.pending
        payment.failure_reason = "Could not confirm with the payment provider. Check status again shortly."
        payment.checkout_error = f"Provider status check failed ({type(exc).__name__})"
        log.warning("Payment verification error provider=%s id=%s type=%s", provider, payment.id, type(exc).__name__)
        return payment
    if confirmed == "pending":
        payment.status = SubscriptionPaymentStatus.pending
        payment.failure_reason = "Provider reports that payment is still pending"
        payment.checkout_error = None
        return payment
    if confirmed == "failed":
        payment.status = SubscriptionPaymentStatus.cancelled
        payment.failure_reason = "Provider reports that payment was cancelled, expired, or reversed"
        payment.checkout_error = None
        return payment
    if confirmed != "completed":
        payment.status = SubscriptionPaymentStatus.verification_error
        payment.failure_reason = "Provider returned an unrecognized payment status; reconcile before another checkout"
        payment.checkout_error = "Provider returned an unrecognized payment status"
        return payment
    async with bypass_rls(db):
        if tenant and (tenant.plan_id != payment.plan_before_id or tenant.plan_expires_at != payment.plan_expires_before):
            payment.status = SubscriptionPaymentStatus.verification_error
            payment.failure_reason = "Store plan changed by an administrator during checkout; reconcile this payment before applying it"
            return payment
        now = datetime.now(timezone.utc)
        start_at = tenant.plan_expires_at if tenant.plan_id == payment.plan_id and tenant.plan_expires_at and tenant.plan_expires_at > now else now
        end_at = start_at + timedelta(days=30)
        payment.status = SubscriptionPaymentStatus.paid
        payment.verified_at = now
        payment.checkout_error = None
        payment.subscription_start = start_at
        payment.subscription_end = end_at
        tenant.plan_id = payment.plan_id
        tenant.plan_expires_at = end_at
        await db.flush()
        redis_cache.defer_invalidation(db, tenant.id, "site")  # the new plan may switch the site editor on
    return payment


def payment_out(payment: SubscriptionPayment) -> dict:
    return {"id": str(payment.id), "provider": payment.provider, "status": payment.status.value,
            "tenant_id": str(payment.tenant_id),
            "plan_name": payment.plan_name, "amount": float(payment.amount), "currency": payment.currency,
            "checkout_url": payment.checkout_url, "provider_ref": payment.provider_ref,
            "transaction_uuid": payment.transaction_uuid,
            "failure_reason": payment.failure_reason,
            "checkout_error": payment.checkout_error,
            "manual_note": payment.manual_note,
            "expires_at": payment.expires_at.isoformat() if payment.expires_at else None,
            "form": (payment.provider_payload or {}).get("form"),
            "subscription_start": payment.subscription_start.isoformat() if payment.subscription_start else None,
            "subscription_end": payment.subscription_end.isoformat() if payment.subscription_end else None,
            "created_at": payment.created_at.isoformat() if payment.created_at else None}


async def history(db: AsyncSession, tenant_id=None) -> list[dict]:
    query = select(SubscriptionPayment).order_by(SubscriptionPayment.created_at.desc()).limit(200)
    if tenant_id:
        query = query.where(SubscriptionPayment.tenant_id == tenant_id)
    async with bypass_rls(db):
        rows = (await db.execute(query)).scalars().all()
    return [{k: v for k, v in payment_out(row).items() if k not in ("form", "checkout_url")} for row in rows]

"""Khalti checkout and verification for a tenant's own storefront orders."""
import logging
from decimal import Decimal, ROUND_HALF_UP
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import decrypt_payment_secret
from app.models import Order, OrderStatus, PaymentStatus, Tenant
from app.services import discord as discord_svc

log = logging.getLogger("kinyo.store_payments")


def _paisa(amount) -> int:
    return int((Decimal(amount) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


async def start(db: AsyncSession, tenant: Tenant, order: Order) -> None:
    if not tenant.khalti_enabled or not tenant.khalti_secret_encrypted:
        raise HTTPException(422, "This store does not accept Khalti payments")
    try:
        secret = decrypt_payment_secret(tenant.khalti_secret_encrypted)
    except ValueError as exc:
        log.error("Store Khalti key decryption failed tenant=%s", tenant.id)
        raise HTTPException(503, "This store's Khalti connection is unavailable") from exc
    cfg = get_settings()
    reference = f"kinyo-order-{uuid4().hex}"
    api_base = cfg.payment_api_url.rstrip("/")
    # Keep the API's return URL independent of host header values supplied by customers.
    return_url = f"{api_base}/v1/public/payments/khalti/return?order={order.number}&store={tenant.slug}"
    root = urlsplit(cfg.platform_root_url)
    if cfg.routing_mode == "path":
        website_url = f"{root.scheme}://{root.netloc}/s/{tenant.slug}"
    else:
        port = f":{root.port}" if root.port else ""
        website_url = f"{root.scheme}://{tenant.slug}{cfg.platform_storefront_suffix}{port}"
    payload = {"return_url": return_url, "website_url": website_url,
               "amount": _paisa(order.total), "purchase_order_id": reference,
               "purchase_order_name": f"Order #{order.number}"}
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post(f"{cfg.khalti_base_url.rstrip('/')}/epayment/initiate/", json=payload,
                headers={"Authorization": f"Key {secret}", "Content-Type": "application/json"})
        response.raise_for_status()
        result = response.json()
        if not result.get("pidx") or not result.get("payment_url"):
            raise ValueError("Khalti response missing checkout reference")
    except Exception as exc:
        log.warning("Store Khalti initiation failed tenant=%s type=%s", tenant.id, type(exc).__name__)
        raise HTTPException(502, "Could not start Khalti checkout. Please try again or choose cash on delivery.") from exc
    order.payment_reference = result["pidx"]
    order.payment_checkout_url = result["payment_url"]


async def verify(db: AsyncSession, tenant: Tenant, order: Order) -> bool:
    # Payment callbacks and order tracking may verify the same order concurrently.
    # Lock and refresh it so only the first successful transition emits a Discord alert.
    await db.execute(
        select(Order).where(Order.id == order.id).with_for_update().execution_options(populate_existing=True)
    )
    if order.payment_status == PaymentStatus.paid or not order.payment_reference:
        return False
    if not tenant.khalti_secret_encrypted:
        return False
    try:
        secret = decrypt_payment_secret(tenant.khalti_secret_encrypted)
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post(f"{get_settings().khalti_base_url.rstrip('/')}/epayment/lookup/",
                json={"pidx": order.payment_reference},
                headers={"Authorization": f"Key {secret}", "Content-Type": "application/json"})
        response.raise_for_status()
        result = response.json()
    except Exception as exc:
        log.warning("Store Khalti verification failed tenant=%s order=%s type=%s", tenant.id, order.number, type(exc).__name__)
        system_hook = discord_svc.encrypted_webhook(tenant, "system_alerts")
        if system_hook:
            await discord_svc.send_system_alert(system_hook, tenant.name, "Payment status could not be checked", f"Khalti verification failed for order #{order.number}; retry the status check.")
        raise HTTPException(503, "Payment status could not be checked yet") from exc
    if result.get("pidx") != order.payment_reference or int(result.get("total_amount", -1)) != _paisa(order.total):
        raise HTTPException(409, "Khalti returned a different order or amount")
    status = str(result.get("status", "")).casefold()
    if status == "completed" and not result.get("refunded", False):
        if order.status == OrderStatus.cancelled:
            raise HTTPException(409, "This order was cancelled; reconcile the Khalti payment with the store owner")
        order.payment_status = PaymentStatus.paid
        order.payment_checkout_url = None
        await db.flush()
        return True
    elif status in ("expired", "user canceled", "user cancelled", "cancelled", "canceled", "refunded") or result.get("refunded", False):
        # A cancelled attempt remains an unpaid order and can be retried safely.
        order.payment_checkout_url = None
        await db.flush()
    return False

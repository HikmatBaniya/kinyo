from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import RedirectResponse
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from app.api.deps import StoreContext, platform_admin, require_roles, store_context
from app.core.database import get_db
from app.core.tenancy import bypass_rls
from app.models import Plan, Role, SubscriptionPayment, SubscriptionPaymentStatus, Tenant, User
from app.schemas import ManualPaymentIn, PaymentStartIn
from app.services import payments
from app.services import platform

router = APIRouter(tags=["payments"])
OWNER = require_roles(Role.owner)


@router.get("/payments/options")
async def payment_options(ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db)):
    return await payments.public_options(db) | {"can_manage_payments": ctx.role == Role.owner}


@router.post("/payments/checkout", status_code=201)
async def payment_checkout(body: PaymentStartIn, ctx: StoreContext = Depends(OWNER), db: AsyncSession = Depends(get_db)):
    payment = await payments.start(db, ctx.tenant, ctx.user, body.plan_id, body.provider)
    return payments.payment_out(payment)


@router.get("/payments/history")
async def payment_history(ctx: StoreContext = Depends(store_context), db: AsyncSession = Depends(get_db)):
    return await payments.history(db, ctx.tenant.id)


@router.post("/payments/{payment_id}/verify")
async def payment_verify(payment_id: UUID, ctx: StoreContext = Depends(OWNER), db: AsyncSession = Depends(get_db)):
    payment = (await db.execute(select(SubscriptionPayment).where(
        SubscriptionPayment.id == payment_id, SubscriptionPayment.tenant_id == ctx.tenant.id
    ))).scalar_one_or_none()
    if not payment:
        raise HTTPException(404, "Payment not found")
    reference = payment.provider_ref or payment.transaction_uuid
    result = await payments.verify(db, payment.provider, reference)
    return payments.payment_out(result)


@router.post("/payments/{payment_id}/cancel")
async def payment_cancel(payment_id: UUID, ctx: StoreContext = Depends(OWNER), db: AsyncSession = Depends(get_db)):
    """Release an attempt the user never completed (e.g. the provider page never opened)."""
    payment = (await db.execute(select(SubscriptionPayment).where(
        SubscriptionPayment.id == payment_id, SubscriptionPayment.tenant_id == ctx.tenant.id
    ))).scalar_one_or_none()
    if not payment:
        raise HTTPException(404, "Payment not found")
    if payment.status not in (SubscriptionPaymentStatus.pending, SubscriptionPaymentStatus.verification_error):
        raise HTTPException(409, "Only an open payment attempt can be cancelled")
    # Ask the provider first: never drop an attempt it reports as paid.
    payment = await payments.verify(db, payment.provider, payment.provider_ref or payment.transaction_uuid)
    if payment.status == SubscriptionPaymentStatus.paid:
        return payments.payment_out(payment)
    if payment.status in (SubscriptionPaymentStatus.pending, SubscriptionPaymentStatus.verification_error):
        if payment.provider_transaction_id:
            raise HTTPException(409, "The provider has a transaction for this attempt; it cannot be cancelled until it is confirmed")
        payment.status = SubscriptionPaymentStatus.cancelled
        payment.failure_reason = "Cancelled by the store owner before the provider confirmed payment"
        payment.checkout_error = None
    return payments.payment_out(payment)


@router.get("/payments/khalti/return")
async def khalti_return(request: Request, db: AsyncSession = Depends(get_db)):
    pidx = request.query_params.get("pidx")
    payment = await payments.verify(db, "khalti", pidx)
    return RedirectResponse(payments.billing_url(payment.tenant_id, payment.status.value), status_code=303)


@router.get("/payments/esewa/return")
async def esewa_return(request: Request, db: AsyncSession = Depends(get_db)):
    encoded = request.query_params.get("data")
    reference = None
    if encoded:
        try:
            decoded = payments._esewa_decode(encoded)
            reference = str(decoded.get("transaction_uuid", ""))
        except Exception:
            raise HTTPException(400, "Invalid eSewa response")
    async with bypass_rls(db):
        payment = (await db.execute(select(SubscriptionPayment).where(
            SubscriptionPayment.provider == "esewa", SubscriptionPayment.transaction_uuid == reference))).scalar_one_or_none()
    if not payment:
        raise HTTPException(404, "Payment reference not found")
    payment = await payments.verify(db, "esewa", payment.transaction_uuid, encoded)
    return RedirectResponse(payments.billing_url(payment.tenant_id, payment.status.value), status_code=303)


@router.get("/payments/esewa/failure/{transaction_uuid}")
@router.get("/payments/esewa/failure")
async def esewa_failure(transaction_uuid: str, db: AsyncSession = Depends(get_db)):
    # Older checkouts used ?transaction_uuid=X; eSewa may append "?data=..." to it.
    transaction_uuid = transaction_uuid.split("?", 1)[0]
    async with bypass_rls(db):
        payment = (await db.execute(select(SubscriptionPayment).where(
            SubscriptionPayment.provider == "esewa", SubscriptionPayment.transaction_uuid == transaction_uuid
        ))).scalar_one_or_none()
    if not payment:
        raise HTTPException(404, "Payment reference not found")
    # This URL is a browser return, not proof of settlement. Query eSewa before
    # returning a final result, so unsuccessful attempts are released for retry.
    payment = await payments.verify(db, "esewa", payment.transaction_uuid, user_returned_failure=True)
    return RedirectResponse(payments.billing_url(payment.tenant_id, payment.status.value), status_code=303)


@router.get("/admin/payments")
async def admin_payment_history(_: User = Depends(platform_admin), db: AsyncSession = Depends(get_db)):
    return await payments.history(db)


@router.post("/admin/payments/manual", status_code=201)
async def admin_record_manual_payment(body: ManualPaymentIn, me: User = Depends(platform_admin), db: AsyncSession = Depends(get_db)):
    now = datetime.now(timezone.utc)
    async with bypass_rls(db):
        tenant = (await db.execute(select(Tenant).where(Tenant.id == body.tenant_id).with_for_update()
                                   .execution_options(populate_existing=True))).scalar_one_or_none()
        if tenant is None:
            raise HTTPException(404, "Store not found")
        plan = await db.get(Plan, body.plan_id)
        if plan is None or not plan.is_active or plan.is_default:
            raise HTTPException(422, "Choose an active paid plan")
        duplicate = (await db.execute(select(SubscriptionPayment.id).where(
            SubscriptionPayment.provider == "manual", SubscriptionPayment.provider_ref == body.reference
        ))).scalar_one_or_none()
        if duplicate:
            raise HTTPException(409, "That manual payment reference has already been used")
        open_payment = (await db.execute(select(SubscriptionPayment.id).where(
            SubscriptionPayment.tenant_id == tenant.id,
            SubscriptionPayment.status.in_((SubscriptionPaymentStatus.pending, SubscriptionPaymentStatus.verification_error))
        ).limit(1))).scalar_one_or_none()
        if open_payment:
            raise HTTPException(409, "Resolve the store's open online payment before recording a manual payment")
        if tenant.plan_id == plan.id and (tenant.plan_expires_at is None or tenant.plan_expires_at > now + timedelta(days=7)):
            raise HTTPException(409, "This store already has that plan; renewal is available during its final seven days")

        start = tenant.plan_expires_at if tenant.plan_id == plan.id and tenant.plan_expires_at and tenant.plan_expires_at > now else now
        payment = SubscriptionPayment(
            tenant_id=tenant.id, user_id=me.id, plan_id=plan.id, plan_name=plan.name,
            plan_before_id=tenant.plan_id, plan_expires_before=tenant.plan_expires_at,
            amount=body.amount, currency="NPR", provider="manual", status=SubscriptionPaymentStatus.paid,
            provider_ref=body.reference, transaction_uuid=f"manual-{uuid4().hex}",
            manual_note=body.note.strip() or None, verified_at=now,
            subscription_start=start, subscription_end=start + timedelta(days=30 * body.term_months),
        )
        try:
            async with db.begin_nested():
                db.add(payment)
                await db.flush()
        except IntegrityError as exc:
            raise HTTPException(409, "That manual payment reference has already been used") from exc
        tenant.plan_id, tenant.plan_expires_at = plan.id, payment.subscription_end
        await db.flush()
        await platform.log(db, me, "payment.manual_record", "payment", payment.id,
                           f"{tenant.name} - {plan.name}", tenant_id=str(tenant.id),
                           reference=body.reference, amount=str(body.amount), term_months=body.term_months)
        return payments.payment_out(payment)

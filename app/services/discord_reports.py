"""Daily and weekly store performance reports for tenant-owned Discord webhooks."""
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenancy import bypass_rls
from app.models import Order, OrderItem, OrderStatus, PaymentStatus, StoreStatus, Tenant
from app.services import discord

NEPAL = timezone(timedelta(hours=5, minutes=45))


def _start(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=NEPAL).astimezone(timezone.utc)


async def _metrics(db: AsyncSession, tenant: Tenant, start_day: date, end_day: date, top_limit: int) -> dict:
    start, end = _start(start_day), _start(end_day)
    conditions = [Order.tenant_id == tenant.id, Order.created_at >= start, Order.created_at < end]
    active_conditions = [*conditions, Order.status != OrderStatus.cancelled]

    orders = int(await db.scalar(select(func.count()).select_from(Order).where(*conditions)) or 0)
    cancelled = int(await db.scalar(select(func.count()).select_from(Order).where(*conditions, Order.status == OrderStatus.cancelled)) or 0)
    active_count, gross_value = (await db.execute(
        select(func.count(), func.coalesce(func.sum(Order.total), 0)).where(*active_conditions)
    )).one()
    active_count = int(active_count or 0)
    gross_value = Decimal(gross_value or 0)
    units = int(await db.scalar(
        select(func.coalesce(func.sum(OrderItem.quantity), 0))
        .join(Order, Order.id == OrderItem.order_id)
        .where(*active_conditions)
    ) or 0)
    paid_value = Decimal(await db.scalar(
        select(func.coalesce(func.sum(Order.total), 0)).where(*active_conditions, Order.payment_status == PaymentStatus.paid)
    ) or 0)
    mix_rows = (await db.execute(
        select(Order.payment_method, func.count())
        .where(*active_conditions)
        .group_by(Order.payment_method)
    )).all()
    payment_mix = ", ".join(f"{method.upper()}: {int(count)}" for method, count in sorted(mix_rows)) or "No orders"
    top_rows = (await db.execute(
        select(OrderItem.product_title, func.sum(OrderItem.quantity).label("units"))
        .join(Order, Order.id == OrderItem.order_id)
        .where(*active_conditions)
        .group_by(OrderItem.product_title)
        .order_by(func.sum(OrderItem.quantity).desc(), OrderItem.product_title.asc())
        .limit(top_limit)
    )).all()
    return {
        "orders": orders,
        "cancelled": cancelled,
        "active_orders": active_count,
        "order_value": gross_value,
        "units": units,
        "average_order_value": gross_value / active_count if active_count else Decimal(0),
        "paid_value": paid_value,
        "payment_mix": payment_mix,
        "top_products": [(name, int(quantity)) for name, quantity in top_rows],
        "currency": tenant.currency,
    }


def _change(current, previous) -> str:
    current, previous = Decimal(current or 0), Decimal(previous or 0)
    if previous == 0:
        return "0%" if current == 0 else "new"
    percent = (current - previous) / previous * 100
    return f"{percent:+.0f}%"


async def _send_period(db: AsyncSession, tenant: Tenant, webhook: str, state: dict, start_day: date, end_day: date, label: str, cadence: str) -> bool | None:
    cursor_key = f"{cadence}_through"
    last = date.fromisoformat(state[cursor_key]) if state.get(cursor_key) else None
    if last is not None and start_day <= last:
        return None
    length = (end_day - start_day).days + 1
    previous_start, previous_end = start_day - timedelta(days=length), start_day
    metrics = await _metrics(db, tenant, start_day, end_day + timedelta(days=1), 5 if cadence == "weekly" else 3)
    previous = await _metrics(db, tenant, previous_start, previous_end, 0)
    metrics["value_change"] = _change(metrics["order_value"], previous["order_value"])
    metrics["order_change"] = _change(metrics["orders"], previous["orders"])
    if await discord.send_report(webhook, tenant.name, f"{cadence.title()} store report", label, metrics):
        state[cursor_key] = start_day.isoformat()
        tenant.discord_report_sends = dict(state)
        return True
    return False


async def send_due(db: AsyncSession) -> dict[str, int]:
    """Send unsent reports for the previous full Nepal day and week, at most once each."""
    today = datetime.now(NEPAL).date()
    yesterday = today - timedelta(days=1)
    result = {"sent": 0, "failed": 0, "skipped": 0}

    async with bypass_rls(db):
        tenants = (await db.execute(
            select(Tenant)
            .where(Tenant.status == StoreStatus.active)
            .with_for_update(of=Tenant)
        )).scalars().all()
        for tenant in tenants:
            config = (tenant.discord_channels or {}).get("reports") or {}
            webhook = discord.encrypted_webhook(tenant, "reports")
            if not webhook:
                continue
            report_state = dict(tenant.discord_report_sends or {})
            if config.get("daily", True):
                first_day = date.fromisoformat(config["daily_from"]) if config.get("daily_from") else yesterday
                if report_state.get("daily_through"):
                    cursor = max(date.fromisoformat(report_state["daily_through"]) + timedelta(days=1), first_day)
                else:
                    cursor = max(first_day, yesterday - timedelta(days=6))
                for offset in range(min(7, max(0, (yesterday - cursor).days + 1))):
                    day = cursor + timedelta(days=offset)
                    label = day.strftime("%A, %B ") + str(day.day) + day.strftime(", %Y")
                    sent = await _send_period(db, tenant, webhook, report_state, day, day, label, "daily")
                    if sent:
                        result["sent"] += 1
                    elif sent is False:
                        result["failed"] += 1
                        break

            if config.get("weekly", False):
                week_start = today - timedelta(days=today.weekday() + 7)
                first_week = date.fromisoformat(config["weekly_from"]) if config.get("weekly_from") else week_start
                first_week += timedelta(days=(7 - first_week.weekday()) % 7)
                cursor = date.fromisoformat(report_state["weekly_through"]) + timedelta(days=7) if report_state.get("weekly_through") else first_week
                cursor = max(cursor, first_week)
                for _ in range(min(4, max(0, (week_start - cursor).days // 7 + 1))):
                    week_end = cursor + timedelta(days=6)
                    label = f"{cursor:%b} {cursor.day} - {week_end:%b} {week_end.day}, {week_end:%Y}"
                    sent = await _send_period(db, tenant, webhook, report_state, cursor, week_end, label, "weekly")
                    if sent:
                        result["sent"] += 1
                        cursor += timedelta(days=7)
                    elif sent is False:
                        result["failed"] += 1
                        break
        await db.flush()

    return result

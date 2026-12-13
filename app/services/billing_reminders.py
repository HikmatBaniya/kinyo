"""Scheduled owner emails for subscription expiry."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.tenancy import bypass_rls
from app.models import Membership, Plan, Role, StoreStatus, Tenant, User
from app.services import email
from app.services import discord

# Nepal uses a fixed UTC+05:45 offset year-round; no OS timezone database needed.
NEPAL = timezone(timedelta(hours=5, minutes=45))
REMINDER_DAYS = (30, 7, 1)


async def send_due(db: AsyncSession) -> dict[str, int]:
    """Send each 30, 7, and 1 day reminder once per subscription end date."""
    now = datetime.now(timezone.utc)
    today = now.astimezone(NEPAL).date()
    result = {"sent": 0, "failed": 0, "skipped": 0}
    settings = get_settings()

    async with bypass_rls(db):
        rows = (await db.execute(
            select(Tenant, User)
            .join(Membership, Membership.tenant_id == Tenant.id)
            .join(User, User.id == Membership.user_id)
            .where(
                Tenant.status == StoreStatus.active,
                Tenant.plan_id.is_not(None),
                Tenant.plan_expires_at.is_not(None),
                Membership.role == Role.owner,
                User.is_active.is_(True),
            )
            .with_for_update(of=Tenant)
        )).all()

        for tenant, owner in rows:
            expiry = tenant.plan_expires_at
            days = (expiry.astimezone(NEPAL).date() - today).days
            if days not in REMINDER_DAYS:
                continue
            key = f"{expiry.isoformat()}:{days}"
            sent = dict(tenant.plan_reminders_sent or {})
            email_key, discord_key = f"{key}:email", f"{key}:discord"
            email_already_sent = key in sent or email_key in sent
            basic_hook = discord.encrypted_webhook(tenant, "basic")
            discord_already_sent = not basic_hook or discord_key in sent
            if email_already_sent and discord_already_sent:
                result["skipped"] += 1
                continue
            plan = await db.get(Plan, tenant.plan_id)
            if plan is None:
                result["skipped"] += 1
                continue

            url = f"{settings.dashboard_url.rstrip('/')}/store/{tenant.id}/billing"
            end_date = expiry.astimezone(NEPAL).date()
            subject, html_body, text_body = email.subscription_reminder(
                owner.full_name, tenant.name, plan.name,
                f"{end_date:%B} {end_date.day}, {end_date.year}", days, url,
            )
            email_ok = email_already_sent
            if not email_already_sent:
                email_ok, _error = await email.send(owner.email, subject, html_body, text_body)
            discord_ok = discord_already_sent
            if basic_hook and not discord_already_sent:
                discord_ok = await discord.send_basic(
                    basic_hook, tenant.name, f"Subscription ends in {days} days",
                    f"The {plan.name} plan ends on {end_date:%B} {end_date.day}, {end_date.year}.",
                )
            if not email_ok:
                result["failed"] += 1
            else:
                result["sent"] += 1
                sent[email_key] = sent.get(email_key) or now.isoformat()
            if discord_ok and basic_hook:
                sent[discord_key] = sent.get(discord_key) or now.isoformat()
            if email_ok or discord_ok:
                tenant.plan_reminders_sent = sent
        await db.flush()

    return result

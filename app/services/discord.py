"""Per-store Discord webhooks, encrypted at rest and scoped by notification category."""
import logging
import re
from urllib.parse import urlsplit

import httpx

from app.core.security import decrypt_payment_secret

log = logging.getLogger("kinyo.discord")
COLOR = 0x5865F2
CHANNELS = ("basic", "orders", "payments", "system_alerts", "reports")
_WEBHOOK_PATH = re.compile(r"^/api/webhooks/\d+/[A-Za-z0-9._-]+$")


def valid_webhook_url(value: str) -> bool:
    """Only accept HTTPS Discord webhook URLs; prevents the integration becoming an SSRF proxy."""
    try:
        parsed = urlsplit(value.strip())
        return (
            parsed.scheme == "https"
            and parsed.hostname in {"discord.com", "discordapp.com"}
            and parsed.port in (None, 443)
            and parsed.username is None
            and parsed.password is None
            and not parsed.query
            and not parsed.fragment
            and bool(_WEBHOOK_PATH.fullmatch(parsed.path))
        )
    except ValueError:
        return False


def encrypted_webhook(tenant, channel: str) -> str | None:
    entry = (tenant.discord_channels or {}).get(channel) or {}
    encrypted = entry.get("webhook_encrypted")
    if not encrypted:
        return None
    try:
        url = decrypt_payment_secret(encrypted)
    except ValueError:
        log.error("Discord webhook decryption failed tenant=%s channel=%s", tenant.id, channel)
        return None
    return url if valid_webhook_url(url) else None


async def _post(webhook_url: str, payload: dict, channel: str) -> bool:
    if not valid_webhook_url(webhook_url):
        log.warning("Discord webhook is invalid for category=%s", channel)
        return False
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            response = await client.post(webhook_url, json={**payload, "allowed_mentions": {"parse": []}})
    except httpx.HTTPError as exc:
        log.warning("Discord webhook request failed category=%s error=%s", channel, type(exc).__name__)
        return False
    if response.status_code >= 300:
        log.warning("Discord webhook rejected a notification category=%s status=%s", channel, response.status_code)
        return False
    return True


async def send_test(webhook_url: str, store_name: str, channel: str) -> bool:
    return await _post(webhook_url, {
        "embeds": [{
            "title": f"{channel.replace('_', ' ').title()} channel connected",
            "description": f"Test notification for **{store_name}** from Kinyo.",
            "color": COLOR,
            "footer": {"text": "Kinyo · Integrations"},
        }],
    }, channel)


async def send_basic(webhook_url: str, store_name: str, title: str, description: str) -> bool:
    return await _post(webhook_url, {"embeds": [{
        "title": title, "description": f"**{store_name}** · {description}", "color": COLOR,
        "footer": {"text": "Kinyo · Store notifications"},
    }]}, "basic")


async def send_order(webhook_url: str, store_name: str, order_number: int, total: str, payment_method: str) -> bool:
    return await _post(webhook_url, {"embeds": [{
        "title": f"New order #{order_number}",
        "description": f"A new order was placed at **{store_name}**.",
        "color": COLOR,
        "fields": [
            {"name": "Order total", "value": f"Rs. {total}", "inline": True},
            {"name": "Payment method", "value": payment_method.upper(), "inline": True},
        ],
        "footer": {"text": "Kinyo · Orders"},
    }]}, "orders")


async def send_payment(webhook_url: str, store_name: str, order_number: int, total: str) -> bool:
    return await _post(webhook_url, {"embeds": [{
        "title": f"Payment received · order #{order_number}",
        "description": f"An online payment was confirmed for **{store_name}**.",
        "color": 0x57F287,
        "fields": [{"name": "Amount", "value": f"Rs. {total}", "inline": True}],
        "footer": {"text": "Kinyo · Payments"},
    }]}, "payments")


async def send_system_alert(webhook_url: str, store_name: str, title: str, description: str) -> bool:
    return await _post(webhook_url, {"embeds": [{
        "title": title, "description": f"**{store_name}** · {description}", "color": 0xED4245,
        "footer": {"text": "Kinyo · System alerts"},
    }]}, "system_alerts")


async def send_report(webhook_url: str, store_name: str, title: str, period: str, metrics: dict) -> bool:
    fields = [
        {"name": "Orders", "value": str(metrics["orders"]), "inline": True},
        {"name": "Order value", "value": f"{metrics['currency']} {metrics['order_value']:,.2f}", "inline": True},
        {"name": "Units sold", "value": str(metrics["units"]), "inline": True},
        {"name": "Cancelled", "value": str(metrics["cancelled"]), "inline": True},
        {"name": "Avg. order value", "value": f"{metrics['currency']} {metrics['average_order_value']:,.2f}", "inline": True},
        {"name": "Paid orders", "value": f"{metrics['currency']} {metrics['paid_value']:,.2f}", "inline": True},
        {"name": "Payment mix", "value": metrics["payment_mix"], "inline": False},
        {"name": "vs previous", "value": f"Order value {metrics['value_change']} · Orders {metrics['order_change']}", "inline": False},
    ]
    if metrics["top_products"]:
        products = "\n".join(f"{index}. {name} — {quantity} sold" for index, (name, quantity) in enumerate(metrics["top_products"], 1))
        fields.append({"name": "Top products", "value": products, "inline": False})
    return await _post(webhook_url, {"embeds": [{
        "title": title,
        "description": f"**{store_name}** · {period}",
        "color": 0x2ECC71,
        "fields": fields,
        "footer": {"text": "Kinyo · Store report"},
    }]}, "reports")

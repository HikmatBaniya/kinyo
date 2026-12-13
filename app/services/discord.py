"""Discord notifications sent through the server-side webhook configured for Kinyo."""
import logging

import httpx

from app.core.config import get_settings

log = logging.getLogger("kinyo.discord")
COLOR = 0x5865F2


async def _post(payload: dict) -> bool:
    webhook = get_settings().discord_webhook_url
    if not webhook:
        return False
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            response = await client.post(webhook, json={**payload, "allowed_mentions": {"parse": []}})
    except httpx.HTTPError as exc:
        log.warning("Discord webhook request failed: %s", type(exc).__name__)
        return False
    if response.status_code >= 300:
        log.warning("Discord webhook rejected a notification (HTTP %s)", response.status_code)
        return False
    return True


async def send_test(store_name: str) -> bool:
    return await _post({
        "embeds": [{
            "title": "Discord is connected",
            "description": f"Test notification for **{store_name}** from Kinyo.",
            "color": COLOR,
            "footer": {"text": "Kinyo · Integrations"},
        }],
    })


async def send_new_order(store_name: str, order_number: int, total: str, payment_method: str) -> bool:
    return await _post({
        "embeds": [{
            "title": f"New order #{order_number}",
            "description": f"A new order was placed at **{store_name}**.",
            "color": COLOR,
            "fields": [
                {"name": "Order total", "value": f"Rs. {total}", "inline": True},
                {"name": "Payment", "value": payment_method.upper(), "inline": True},
            ],
            "footer": {"text": "Kinyo · Store notifications"},
        }],
    })

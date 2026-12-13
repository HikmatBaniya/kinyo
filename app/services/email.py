"""Transactional email through Resend's HTTP API.

Sending never raises: callers get (ok, error) and decide what to tell the user. Without
RESEND_API_KEY the message is logged instead, so local development works with no setup.
"""
import html
import logging

import httpx

from app.core.config import get_settings

log = logging.getLogger("kinyo.email")
RESEND_URL = "https://api.resend.com/emails"


async def send(to: str, subject: str, html_body: str, text_body: str) -> tuple[bool, str | None]:
    s = get_settings()
    if not s.resend_api_key:
        log.warning("RESEND_API_KEY not set; email not sent.\nTo: %s\nSubject: %s\n\n%s", to, subject, text_body)
        print(f"[email not sent: no RESEND_API_KEY] to={to} subject={subject}\n{text_body}", flush=True)
        return False, "Email is not set up on this server"
    try:
        async with httpx.AsyncClient(timeout=8) as http:
            r = await http.post(
                RESEND_URL,
                headers={"Authorization": f"Bearer {s.resend_api_key}"},
                json={"from": s.email_from, "to": [to], "subject": subject, "html": html_body, "text": text_body},
            )
    except httpx.HTTPError as e:
        log.warning("Email to %s failed: %s", to, e)
        return False, "Couldn't reach the email service"
    if r.status_code >= 300:
        try:
            msg = str(r.json().get("message") or r.text)
        except ValueError:
            msg = r.text
        log.warning("Email to %s rejected (%s): %s", to, r.status_code, msg)
        return False, msg[:300] or f"Email service error {r.status_code}"
    return True, None


def _layout(heading: str, paragraphs: list[str], button: tuple[str, str] | None = None, footer: str = "") -> str:
    btn = ""
    if button:
        label, url = button
        btn = (f'<p style="margin:28px 0"><a href="{html.escape(url)}" style="background:#14183a;color:#fff;'
               f'padding:13px 22px;border-radius:12px;text-decoration:none;font-weight:700;display:inline-block">'
               f'{html.escape(label)}</a></p>'
               f'<p style="font-size:12px;color:#6b7090">Or paste this link into your browser:<br>'
               f'<span style="word-break:break-all">{html.escape(url)}</span></p>')
    body = "".join(f'<p style="margin:0 0 14px;line-height:1.55">{p}</p>' for p in paragraphs)
    foot = f'<p style="font-size:12px;color:#8a8fa8;margin-top:28px">{footer}</p>' if footer else ""
    return (f'<div style="font-family:-apple-system,Segoe UI,Roboto,sans-serif;max-width:520px;margin:0 auto;'
            f'padding:32px 24px;color:#14183a"><p style="font-weight:800;font-size:20px;margin:0 0 24px">'
            f'<span style="background:#f5a623;border-radius:8px;padding:2px 8px">K</span> kinyo</p>'
            f'<h1 style="font-size:22px;margin:0 0 16px">{heading}</h1>{body}{btn}{foot}</div>')


def invitation(store: str, inviter: str, role: str, url: str, days: int) -> tuple[str, str, str]:
    e = html.escape
    subject = f"{inviter} invited you to help run {store} on Kinyo"
    h = _layout(
        f"Join {e(store)} on Kinyo",
        [f"<b>{e(inviter)}</b> invited you to join the <b>{e(store)}</b> team as <b>{e(role)}</b>.",
         "You don't need a Kinyo account yet: the link lets you set one up in under a minute."],
        ("Accept invitation", url),
        f"This invitation expires in {days} days. If you weren't expecting it, you can ignore this email or decline it from the link.",
    )
    t = (f"{inviter} invited you to join the {store} team on Kinyo as {role}.\n\n"
         f"Accept the invitation: {url}\n\nThis link expires in {days} days. If you weren't expecting it, ignore this email.")
    return subject, h, t


def added_to_team(store: str, inviter: str, role: str, url: str) -> tuple[str, str, str]:
    e = html.escape
    subject = f"You've been added to {store} on Kinyo"
    h = _layout(
        f"You're on the {e(store)} team",
        [f"<b>{e(inviter)}</b> added you to <b>{e(store)}</b> as <b>{e(role)}</b>.",
         "The store is now in your store list when you sign in."],
        ("Open dashboard", url),
        "If you don't want to be on this team, you can leave it from the Team page.",
    )
    t = f"{inviter} added you to {store} on Kinyo as {role}.\n\nOpen your dashboard: {url}"
    return subject, h, t


def invite_accepted(store: str, member: str, role: str, url: str) -> tuple[str, str, str]:
    e = html.escape
    subject = f"{member} joined {store}"
    h = _layout(f"{e(member)} joined your team", [f"<b>{e(member)}</b> accepted your invitation and is now a <b>{e(role)}</b> at <b>{e(store)}</b>."], ("View team", url))
    t = f"{member} accepted your invitation and is now a {role} at {store}.\n\nView your team: {url}"
    return subject, h, t


def password_reset(name: str, url: str, minutes: int) -> tuple[str, str, str]:
    e = html.escape
    subject = "Reset your Kinyo password"
    h = _layout(
        "Reset your password",
        [f"Hi {e(name)},", "Someone asked to reset the password for your Kinyo account. If it was you, choose a new password with the button below."],
        ("Choose a new password", url),
        f"This link works once and expires in {minutes} minutes. If you didn't ask for this, ignore this email: your password stays the same.",
    )
    t = (f"Hi {name},\n\nSomeone asked to reset the password for your Kinyo account.\n\nChoose a new password: {url}\n\n"
         f"This link works once and expires in {minutes} minutes. If you didn't ask for this, ignore this email.")
    return subject, h, t


def subscription_reminder(name: str, store: str, plan: str, ends_on: str, days: int, url: str) -> tuple[str, str, str]:
    e = html.escape
    when = "today" if days == 0 else f"in {days} days"
    subject = f"{store}'s Kinyo plan ends {when}"
    h = _layout(
        f"Your {e(plan)} plan ends {when}",
        [f"Hi {e(name)},", f"The Kinyo subscription for <b>{e(store)}</b> ends on <b>{e(ends_on)}</b>. Renew it before then to keep the plan features and limits you use.", "Kinyo subscriptions do not renew automatically. You can review available plans and pay from Billing."],
        ("Review subscription", url),
        "If you have already renewed, you can ignore this reminder.",
    )
    t = (f"Hi {name},\n\nThe Kinyo subscription for {store} ends on {ends_on}. Renew it before then to keep the plan features and limits you use.\n"
         f"Kinyo subscriptions do not renew automatically. Review available plans and pay from Billing: {url}\n\n"
         "If you have already renewed, you can ignore this reminder.")
    return subject, h, t

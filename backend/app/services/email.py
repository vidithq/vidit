"""Transactional email: SMTP or Resend in deployment, console echo in dev/test.

Resend uses one ``httpx`` call to ``POST /emails`` (no SDK). SMTP uses the
Python standard library (``smtplib`` and ``email.message.EmailMessage``).

``EMAIL_PROVIDER=resend`` needs ``RESEND_API_KEY`` and ``EMAIL_FROM``.
``EMAIL_PROVIDER=smtp`` needs ``SMTP_HOST`` and ``EMAIL_FROM``.

Every builder renders through ``email_layout``, so each message carries an
HTML part and a plain-text part with the same content.

``send`` raises ``EmailSendError`` on any transport error, and its subclass
``EmailRejectedError`` when the provider answered with a refusal, so the
message was certainly not sent. Callers swallow and log:
``/auth/forgot-password`` answers 204 either way (a 500 would disclose user
existence), and ``/auth/register`` must still insert the pending registration
during a mail provider outage.
"""

from __future__ import annotations

import logging
import smtplib
import ssl
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from email.message import EmailMessage
from typing import Literal

import httpx

from app.config import settings
from app.services.email_layout import (
    Action,
    Block,
    Content,
    app_url,
    render_html,
    render_text,
    settings_url,
)
from app.services.tweet_ingest import WARNING_MESSAGES

logger = logging.getLogger(__name__)


class EmailSendError(RuntimeError):
    pass


class EmailRejectedError(EmailSendError):
    pass


@dataclass(frozen=True)
class Email:
    to: str
    subject: str
    text: str
    html: str
    headers: Mapping[str, str] = field(default_factory=dict)


def _compose(
    *, to: str, subject: str, content: Content, headers: Mapping[str, str] | None = None
) -> Email:
    return Email(
        to=to,
        subject=subject,
        text=render_text(content),
        html=render_html(content, subject=subject),
        headers=dict(headers or {}),
    )


_RESEND_ENDPOINT = "https://api.resend.com/emails"
_SMTP_TIMEOUT_SECONDS = 10.0
_CONSOLE_FALLBACK_FROM = "noreply@localhost"


def _from_address() -> str:
    sender = settings.email_from.strip() or _CONSOLE_FALLBACK_FROM
    if settings.email_from_name:
        return f"{settings.email_from_name} <{sender}>"
    return sender


def _send_console(email: Email) -> None:
    headers = "".join(f"{name}: {value}\n" for name, value in email.headers.items())
    body = (
        f"\n=== DEV EMAIL ({settings.email_provider}) ===\n"
        f"From: {_from_address()}\n"
        f"To:   {email.to}\n"
        f"Subj: {email.subject}\n"
        f"{headers}\n"
        f"{email.text}\n"
        f"=== HTML part ===\n"
        f"{email.html}"
        f"=== end ===\n"
    )
    # print, not logger.info: LOG_LEVEL cannot drop it, and it prints as one block.
    print(body, flush=True)


def _send_resend(email: Email, *, client: httpx.Client | None = None) -> None:
    if not settings.resend_api_key:
        raise EmailRejectedError("RESEND_API_KEY is empty but EMAIL_PROVIDER=resend")
    if not settings.email_from.strip():
        raise EmailRejectedError("EMAIL_FROM is empty but EMAIL_PROVIDER=resend")

    payload: dict[str, object] = {
        "from": _from_address(),
        "to": [email.to],
        "subject": email.subject,
        "text": email.text,
        "html": email.html,
    }
    if email.headers:
        payload["headers"] = dict(email.headers)

    headers = {"Authorization": f"Bearer {settings.resend_api_key}"}
    try:
        if client is None:
            with httpx.Client(timeout=10.0) as own_client:
                resp = own_client.post(_RESEND_ENDPOINT, json=payload, headers=headers)
        else:
            resp = client.post(_RESEND_ENDPOINT, json=payload, headers=headers)
    except httpx.HTTPError as exc:
        raise EmailSendError(f"transport error sending to Resend: {exc}") from exc

    if resp.status_code >= 300:
        # No body in the message: Resend echoes the recipient address, which
        # would defeat anti-enumeration.
        raise EmailRejectedError(
            f"Resend returned {resp.status_code} (see Resend dashboard for body)"
        )


def _build_smtp_message(email: Email) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = _from_address()
    msg["To"] = email.to
    msg["Subject"] = email.subject
    for name, value in email.headers.items():
        msg[name] = value
    msg.set_content(email.text)
    msg.add_alternative(email.html, subtype="html")
    return msg


def _send_smtp(email: Email) -> None:
    host = settings.smtp_host.strip()
    if not host:
        raise EmailRejectedError("SMTP_HOST is empty but EMAIL_PROVIDER=smtp")
    sender = settings.email_from.strip()
    if not sender:
        raise EmailRejectedError("EMAIL_FROM is empty but EMAIL_PROVIDER=smtp")

    msg = _build_smtp_message(email)
    context = ssl.create_default_context()
    try:
        conn_cm: smtplib.SMTP = (
            smtplib.SMTP_SSL(
                host,
                settings.smtp_port,
                timeout=_SMTP_TIMEOUT_SECONDS,
                context=context,
            )
            if settings.smtp_use_ssl
            else smtplib.SMTP(host, settings.smtp_port, timeout=_SMTP_TIMEOUT_SECONDS)
        )
        with conn_cm as conn:
            conn.ehlo()
            if not settings.smtp_use_ssl and settings.smtp_use_tls:
                conn.starttls(context=context)
                conn.ehlo()
            if settings.smtp_username:
                conn.login(settings.smtp_username, settings.smtp_password)
            refused = conn.send_message(msg, from_addr=sender, to_addrs=[email.to])
            if refused:
                # Never echo recipient addresses in the error (anti-enumeration).
                raise EmailRejectedError("SMTP server refused recipient")
    except EmailSendError:
        raise
    except smtplib.SMTPRecipientsRefused as exc:
        raise EmailRejectedError("SMTP server refused recipient") from exc
    except smtplib.SMTPResponseException as exc:
        raise EmailRejectedError(f"SMTP server returned {exc.smtp_code}") from exc
    except smtplib.SMTPNotSupportedError as exc:
        raise EmailRejectedError(f"SMTP server does not support requested feature: {exc}") from exc
    except (smtplib.SMTPException, OSError) as exc:
        raise EmailSendError(f"transport error sending via SMTP: {exc}") from exc


def send(email: Email, *, client: httpx.Client | None = None) -> None:
    provider: Literal["console", "resend", "smtp"] = settings.email_provider
    if provider == "console":
        _send_console(email)
        return
    if provider == "resend":
        _send_resend(email, client=client)
        return
    if provider == "smtp":
        _send_smtp(email)
        return
    raise EmailSendError(f"unknown EMAIL_PROVIDER: {provider!r}")


def send_best_effort(message: Email, *, what: str) -> None:
    """Send ``message``, logging a failure instead of raising.

    The log line names ``what`` and never the recipient address.
    """
    try:
        send(message)
    except EmailSendError as exc:
        logger.warning("%s email send failed: %s", what, exc)


def password_reset_email(*, to: str, link: str) -> Email:
    ttl = settings.password_reset_token_minutes
    return _compose(
        to=to,
        subject="Reset your Vidit password",
        content=Content(
            heading="Reset your password",
            blocks=[
                "Someone asked to reset the password on the Vidit account that uses this "
                f"address. To set a new password, follow the link within {ttl} minutes.",
            ],
            action=Action("Set a new password", link),
            note="If you did not ask for a reset, ignore this email: your password is "
            "unchanged. The link works once.",
        ),
    )


def password_changed_email(*, to: str) -> Email:
    """Out-of-band notice that the password was rotated, so an attacker who has the password is detectable.

    No IP / UA / geo (they confuse a travelling owner). The forgot-password
    link is the recovery surface, not a deep link into change-password.
    """
    return _compose(
        to=to,
        subject="Your Vidit password was changed",
        content=Content(
            heading="Your password was changed",
            blocks=[
                "The password on your Vidit account was just changed. If it was you, "
                "you have nothing to do.",
                "If you did not change it, your account may be compromised. Recover it by "
                "resetting the password.",
            ],
            action=Action("Reset your password", app_url("/forgot-password")),
        ),
    )


def drafts_link(username: str) -> str:
    return app_url(f"/profile/{username}/drafts")


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'s' if count != 1 else ''}"


def archive_import_complete_email(
    *,
    to: str,
    created: int,
    updated: int,
    skipped: int,
    failed: int,
    warnings: dict[str, int] | None = None,
    drafts_link: str,
) -> Email:
    # The four counts are disjoint. Only the headline is unconditional.
    counts = [f"{_plural(created, 'new draft')} created"]
    if updated:
        counts.append(f"{_plural(updated, 'existing draft')} updated")
    if skipped:
        counts.append(f"{skipped} already imported")
    if failed:
        counts.append(f"{failed} could not be imported")
    # Warnings cut across two of the four buckets, so they get their own
    # heading. Wording comes from ``tweet_ingest.WARNING_MESSAGES``, shared with
    # the bot reply and the import panel; the email counts drafts, not posts.
    raised = warnings or {}
    flagged = tuple(
        f"{_plural(raised[code], 'draft')}: {message}"
        for code, message in WARNING_MESSAGES.items()
        if raised.get(code)
    )
    blocks: list[Block] = ["Your X archive finished importing.", tuple(counts)]
    if flagged:
        blocks += ["What to look at first:", flagged]
    blocks.append(
        "Each draft is attributed to you. Review them and geolocate the ones you vouch for."
    )
    return _compose(
        to=to,
        subject="Your X archive import is done",
        content=Content(
            heading="Your archive import is done",
            blocks=blocks,
            action=Action("Review your drafts", drafts_link),
        ),
    )


def archive_import_failed_email(*, to: str) -> Email:
    return _compose(
        to=to,
        subject="Your X archive import failed",
        content=Content(
            heading="Your archive import failed",
            blocks=[
                "Something went wrong while importing your X archive and the import stopped. "
                "Anything imported before the failure is kept, and uploading the same archive "
                "again skips it and continues from there.",
            ],
            action=Action("Upload the archive again", app_url("/import#archive")),
            note="If it keeps failing, reach out on the Discord linked from the site footer.",
        ),
    )


def completion_digest_email(*, to: str, count: int, link: str) -> Email:
    """Thin on purpose: no titles, since the queue is the source of truth."""
    plural = "s" if count != 1 else ""
    return _compose(
        to=to,
        subject=f"{count} Vidit draft{plural} to review",
        content=Content(
            heading=f"{_plural(count, 'draft')} to review",
            blocks=[
                f"You have {_plural(count, 'imported draft')} not published yet. Each one "
                "waits on the two calls only you can make: which conflict it belongs to, and "
                "what the footage was shot with.",
                "Open the queue and choose Start reviewing to go through them one by one: "
                "set the conflict and the source kind, then publish each.",
            ],
            action=Action("Open your drafts", link),
        ),
    )


_REPORT_TARGET_PATHS: dict[str, str] = {
    "event": "/events",
    "case": "/cases",
    "site": "/sites",
    "source": "/sources",
    "assist run": "/assist",
    "assist_run": "/assist",
}

_REPORT_RESOLUTION_PROSE: dict[str, str] = {
    "hidden": "Removed from public view.",
    "marked_graphic": "Marked as sensitive (graphic content warning applied).",
    "dismissed": "Kept online after review.",
}


def _report_target_url(target: str, target_id: str) -> str:
    prefix = _REPORT_TARGET_PATHS.get(target, f"/{target}s")
    return app_url(f"{prefix}/{target_id}")


def content_report_email(
    *,
    to: str,
    target: str,
    target_id: str,
    target_title: str,
    reason: str,
    details: str | None,
    reporter: str,
    created_at: datetime,
    reporter_name: str | None = None,
    reporter_email: str | None = None,
    good_faith_confirmed: bool = False,
    anonymous_csam: bool = False,
) -> Email:
    """``target`` is ``event``, ``case``, ``site``, ``source`` or ``assist run`` and names every
    line that describes the thing."""
    label = target.capitalize()
    summary_lines = [
        f"{label}: {target_title}",
        f"{label} id: {target_id}",
        f"Reason: {reason}",
        f"Account: {reporter}",
    ]
    if reporter_name:
        summary_lines.append(f"Name: {reporter_name}")
    if reporter_email:
        summary_lines.append(f"Email: {reporter_email}")
    if anonymous_csam:
        summary_lines.append("Contact: anonymous (CSAM exception, DSA art. 16)")
    if good_faith_confirmed:
        summary_lines.append("Good-faith declaration: confirmed")
    summary_lines.append(f"Filed: {created_at.isoformat()}")

    blocks: list[Block] = [
        f"A viewer reported {'an' if target[0] in 'aeiou' else 'a'} {target} on Vidit.",
        tuple(summary_lines),
    ]
    if details:
        blocks += ["Details:", details]
    return _compose(
        to=to,
        subject=f"Vidit content report: {reason}",
        content=Content(
            heading="New content report",
            blocks=blocks,
            action=Action("Resolve it in the admin console", app_url("/admin")),
            note=f"The reported {target}: {_report_target_url(target, target_id)}",
        ),
    )


def content_report_receipt_email(
    *,
    to: str,
    report_id: str,
    target: str,
    target_id: str,
    target_title: str,
    reason: str,
    created_at: datetime,
) -> Email:
    """Confirmation of receipt sent to a reporter who supplied an email address (DSA art. 16(4))."""
    label = target.capitalize()
    target_url = _report_target_url(target, target_id)
    blocks: list[Block] = [
        f"We received your report about {'an' if target[0] in 'aeiou' else 'a'} {target} on Vidit.",
        (
            f"Report id: {report_id}",
            f"{label}: {target_title}",
            f"Reason: {reason}",
            f"Received: {created_at.isoformat()}",
        ),
        "An administrator will review it and send the decision to this email address.",
    ]
    return _compose(
        to=to,
        subject="We received your Vidit report",
        content=Content(
            heading="Report received",
            blocks=blocks,
            action=Action(f"View the reported {target}", target_url),
            note=(
                "Your name and email address are kept only to process this report and are "
                "erased automatically after the retention period described in the privacy policy."
            ),
        ),
    )


def content_report_resolution_email(
    *,
    to: str,
    report_id: str,
    target: str,
    target_id: str | None,
    target_title: str | None,
    reason: str,
    resolution: str,
    resolution_note: str | None,
    resolved_at: datetime,
) -> Email:
    """Decision notice sent to a reporter who supplied an email address (DSA art. 16(5))."""
    label = target.capitalize()
    verdict = _REPORT_RESOLUTION_PROSE.get(resolution, resolution)
    summary_lines = [
        f"Report id: {report_id}",
        f"Reason: {reason}",
        f"Decision: {verdict}",
        f"Decided: {resolved_at.isoformat()}",
    ]
    if target_title:
        summary_lines.insert(1, f"{label}: {target_title}")

    blocks: list[Block] = [
        f"An administrator has reviewed your report on Vidit ({report_id}).",
        tuple(summary_lines),
    ]
    if resolution_note:
        blocks += ["Moderator note:", resolution_note]

    contact = settings.report_notify_email
    if contact:
        redress = (
            f"If you disagree with this decision, write to {contact} referencing report "
            f"{report_id} to request a review. You may also seek redress before the competent courts."
        )
    else:
        redress = (
            "If you disagree with this decision, you can contact the site operator listed on "
            "the legal notice page or seek redress before the competent courts."
        )

    action = (
        Action(f"View the {target}", _report_target_url(target, target_id))
        if target_id is not None and resolution != "hidden"
        else Action("Open the legal notice", app_url("/legal"))
    )
    return _compose(
        to=to,
        subject="Decision on your Vidit report",
        content=Content(
            heading="Decision on your report",
            blocks=blocks,
            action=action,
            note=redress,
        ),
    )


def registration_confirmation_email(*, to: str, link: str) -> Email:
    return _compose(
        to=to,
        subject="Confirm your Vidit registration",
        content=Content(
            heading="Confirm your email address",
            blocks=[
                "Welcome to Vidit. To finish creating your account, confirm this email "
                "address within the next 24 hours.",
                "Until you follow the link, no account exists: the registration is held "
                "aside. If you do not confirm, it expires and the address is released.",
                f"Once you are in, the Guides page shows you around: {app_url('/guide')}",
            ],
            action=Action("Confirm your address", link),
            note="If you did not register on Vidit, ignore this email.",
            link_blocks=True,
        ),
    )


def notification_email(*, to: str, subject: str, text: str, action: Action, setting: str) -> Email:
    """A notification: what happened, a link to it, and the switch that sent it. The sender adds
    the one-click unsubscribe of the switch (:func:`one_click_unsubscribe`). ``setting`` is the
    kind's label from :data:`app.models.notification.NOTIFICATION_KIND_LABELS`."""
    return _compose(
        to=to,
        subject=subject,
        content=Content(
            heading=subject,
            blocks=[text],
            action=action,
            note=f"You get this email because email is on for “{setting}”. Change it in your "
            f"notification settings: {settings_url()}",
        ),
    )


def one_click_unsubscribe(message: Email, url: str) -> Email:
    """``message`` with the RFC 8058 headers: a mail client posts ``url`` to unsubscribe."""
    return replace(
        message,
        headers={
            **message.headers,
            "List-Unsubscribe": f"<{url}>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
        },
    )

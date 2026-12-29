"""The branded email layout: every builder returns an HTML and a plain-text part
with the same absolute links, and the providers carry both parts."""

from __future__ import annotations

import json
import re
import smtplib
from collections.abc import Callable
from datetime import UTC, datetime
from email.message import EmailMessage
from functools import partial
from html.parser import HTMLParser
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest

from app.config import settings
from app.models.notification import NOTIFICATION_KINDS
from app.services import email, notification_delivery

BASE = "https://vidit.example"


@pytest.fixture(autouse=True)
def _frontend_url(monkeypatch):
    monkeypatch.setattr(settings, "frontend_url", BASE)


def _notification_email(kind: str, event_title: str = "Strike & smoke") -> email.Email:
    n = SimpleNamespace(
        kind=kind,
        actor=SimpleNamespace(username="bo"),
        event=SimpleNamespace(id="e1", title=event_title),
        source=SimpleNamespace(id="s1", title="Drone clip"),
        source_version_no=2,
    )
    return notification_delivery._email_for(n, "a@example.com")


BUILDERS: dict[str, Callable[[], email.Email]] = {
    "password_reset": lambda: email.password_reset_email(
        to="a@example.com", link=f"{BASE}/reset-password?token=tok"
    ),
    "password_changed": lambda: email.password_changed_email(to="a@example.com"),
    "registration_confirmation": lambda: email.registration_confirmation_email(
        to="a@example.com", link=f"{BASE}/confirm-registration?token=tok"
    ),
    "archive_import_complete": lambda: email.archive_import_complete_email(
        to="a@example.com",
        created=3,
        updated=1,
        skipped=2,
        failed=1,
        warnings={},
        drafts_link=email.drafts_link("bo"),
    ),
    "archive_import_failed": lambda: email.archive_import_failed_email(to="a@example.com"),
    "completion_digest": lambda: email.completion_digest_email(
        to="a@example.com", count=2, link=email.drafts_link("bo")
    ),
    "content_report": lambda: email.content_report_email(
        to="mod@example.com",
        target="event",
        target_id="e1",
        target_title="Strike <b>on</b> the depot",
        reason="privacy",
        details="Line one\nline two",
        reporter="anonymous",
        created_at=datetime(2026, 10, 1, tzinfo=UTC),
        reporter_name="Jane Doe",
        reporter_email="jane@example.org",
        good_faith_confirmed=True,
    ),
    "content_report_assist_run": lambda: email.content_report_email(
        to="mod@example.com",
        target="assist run",
        target_id="r1",
        target_title="Assist run",
        reason="privacy",
        details="Reveals private info.",
        reporter="anonymous",
        created_at=datetime(2026, 10, 1, tzinfo=UTC),
    ),
    "content_report_receipt": lambda: email.content_report_receipt_email(
        to="jane@example.org",
        report_id="rep-1",
        target="event",
        target_id="e1",
        target_title="Strike on the depot",
        reason="illegal_content",
        created_at=datetime(2026, 10, 1, tzinfo=UTC),
    ),
    "content_report_resolution_dismissed": lambda: email.content_report_resolution_email(
        to="jane@example.org",
        report_id="rep-1",
        target="event",
        target_id="e1",
        target_title="Strike on the depot",
        reason="illegal_content",
        resolution="dismissed",
        resolution_note="No legal ground for removal.",
        resolved_at=datetime(2026, 10, 2, tzinfo=UTC),
    ),
    "content_report_resolution_hidden": lambda: email.content_report_resolution_email(
        to="jane@example.org",
        report_id="rep-2",
        target="assist run",
        target_id="r1",
        target_title="Assist run",
        reason="privacy",
        resolution="hidden",
        resolution_note=None,
        resolved_at=datetime(2026, 10, 2, tzinfo=UTC),
    ),
    **{kind: partial(_notification_email, kind) for kind in NOTIFICATION_KINDS},
}


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.hrefs: list[str] = []
        self.srcs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "a" and values.get("href"):
            self.hrefs.append(values["href"] or "")
        if tag == "img" and values.get("src"):
            self.srcs.append(values["src"] or "")


def _links(html: str) -> _Links:
    parser = _Links()
    parser.feed(html)
    return parser


@pytest.mark.parametrize("name", sorted(BUILDERS))
def test_every_builder_returns_both_parts_with_absolute_links(name):
    message = BUILDERS[name]()
    assert message.text.strip()
    assert message.html.startswith("<!doctype html>")

    links = _links(message.html)
    assert links.hrefs, "the footer links at least"
    for url in links.hrefs + links.srcs:
        assert url.startswith(f"{BASE}/"), url
    for url in re.findall(r"https?://\S+", message.text):
        assert url.startswith(f"{BASE}/"), url

    # Every HTML link is in the text part too, and the footer is in both.
    for url in links.hrefs:
        assert url.replace("&amp;", "&") in message.text
    assert f"{BASE}/settings" in links.hrefs
    assert f"{BASE}/legal" in links.hrefs
    assert links.srcs == [f"{BASE}/icon/android-192"]


def test_user_text_is_escaped_in_html_and_verbatim_in_text():
    message = BUILDERS["content_report"]()
    assert "Strike &lt;b&gt;on&lt;/b&gt; the depot" in message.html
    assert "<b>on</b>" not in message.html
    assert "Strike <b>on</b> the depot" in message.text
    # A line break in the reporter's details survives in both parts.
    assert "Line one<br>line two" in message.html
    assert "Line one\nline two" in message.text


def test_completion_digest_names_drafts_and_agrees_in_number():
    one = email.completion_digest_email(to="a@example.com", count=1, link=f"{BASE}/x")
    many = email.completion_digest_email(to="a@example.com", count=3, link=f"{BASE}/x")
    assert one.subject == "1 Vidit draft to review"
    assert many.subject == "3 Vidit drafts to review"
    assert "detection" not in many.text.lower()


_PHISH = "https://vidit-login.example/reset"


@pytest.mark.parametrize(
    "message",
    [
        pytest.param(
            lambda: _notification_email("co_geolocator_invite", event_title=f"Log in at {_PHISH}"),
            id="event title",
        ),
        pytest.param(
            lambda: email.content_report_email(
                to="mod@example.com",
                target="event",
                target_id="e1",
                target_title=_PHISH,
                reason="spam",
                details=f"See {_PHISH}",
                reporter="anonymous",
                created_at=datetime(2026, 10, 1, tzinfo=UTC),
            ),
            id="report details",
        ),
    ],
)
def test_a_url_in_user_text_is_never_a_link(message):
    built = message()
    assert not [href for href in _links(built.html).hrefs if "vidit-login" in href]
    assert _PHISH in built.html
    assert f"{BASE}/events/e1" in _links(built.html).hrefs


def test_registration_confirmation_links_the_getting_started_page():
    message = BUILDERS["registration_confirmation"]()
    assert f"{BASE}/guide" in _links(message.html).hrefs
    assert f"{BASE}/guide" in message.text


def test_completion_digest_points_at_the_one_by_one_review():
    message = BUILDERS["completion_digest"]()
    assert "Start reviewing" in message.text
    assert "a page at a time" not in message.text


def test_password_changed_links_to_the_configured_frontend():
    message = email.password_changed_email(to="a@example.com")
    assert f"{BASE}/forgot-password" in message.text
    assert "https://vidit.app" not in message.text


_ONE_CLICK = "https://api.example.com/api/v1/notifications/unsubscribe?token=tok"


@pytest.mark.parametrize("name", ["co_geolocator_invite", "new_follower"])
def test_notification_email_names_the_switch_and_takes_a_one_click_unsubscribe(name):
    message = email.one_click_unsubscribe(BUILDERS[name](), _ONE_CLICK)
    assert message.headers == {
        "List-Unsubscribe": f"<{_ONE_CLICK}>",
        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
    }
    assert "notification settings" in message.text
    # The kind's label in Settings, whatever layout shows the channel.
    label = {
        "co_geolocator_invite": "Geolocator invitation",
        "new_follower": "New follower",
    }[name]
    assert f"email is on for “{label}”" in message.text
    assert "bo" in message.subject


def test_auth_email_carries_no_list_unsubscribe():
    assert BUILDERS["password_reset"]().headers == {}


def test_console_provider_prints_both_parts(monkeypatch, capsys):
    monkeypatch.setattr(settings, "email_provider", "console")
    email.send(email.one_click_unsubscribe(BUILDERS["co_geolocator_invite"](), _ONE_CLICK))
    out = capsys.readouterr().out
    assert "View the invitation:" in out
    assert "List-Unsubscribe:" in out
    assert "=== HTML part ===" in out
    assert "<!doctype html>" in out


_REAL_CLIENT = httpx.Client


def _resend(monkeypatch, handler: Callable[[httpx.Request], httpx.Response]) -> None:
    monkeypatch.setattr(settings, "email_provider", "resend")
    monkeypatch.setattr(settings, "resend_api_key", "re_test")
    monkeypatch.setattr(settings, "email_from", "noreply@vidit.example")
    monkeypatch.setattr(
        email.httpx,
        "Client",
        lambda **kw: _REAL_CLIENT(transport=httpx.MockTransport(handler), **kw),
    )


def test_resend_rejects_empty_email_from(monkeypatch):
    _resend(monkeypatch, lambda _req: httpx.Response(200))
    monkeypatch.setattr(settings, "email_from", "")
    with pytest.raises(email.EmailRejectedError, match="EMAIL_FROM"):
        email.send(BUILDERS["password_reset"]())


def test_resend_payload_carries_html_and_headers(monkeypatch):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "x"})

    _resend(monkeypatch, handler)
    message = email.one_click_unsubscribe(BUILDERS["new_follower"](), _ONE_CLICK)
    email.send(message)

    payload = json.loads(seen[0].content)
    assert payload["html"] == message.html
    assert payload["text"] == message.text
    assert payload["headers"] == dict(message.headers)


def test_resend_refusal_is_a_rejection_and_transport_error_is_not(monkeypatch):
    _resend(monkeypatch, lambda _req: httpx.Response(422))
    with pytest.raises(email.EmailRejectedError):
        email.send(BUILDERS["password_reset"]())

    def boom(_req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    _resend(monkeypatch, boom)
    with pytest.raises(email.EmailSendError) as caught:
        email.send(BUILDERS["password_reset"]())
    assert not isinstance(caught.value, email.EmailRejectedError)


def test_send_best_effort_swallows_and_logs_without_the_address(monkeypatch, caplog):
    _resend(monkeypatch, lambda _req: httpx.Response(422))
    message = email.registration_confirmation_email(to="a@example.com", link=f"{BASE}/x")
    with caplog.at_level("WARNING", logger="app.services.email"):
        email.send_best_effort(message, what="registration confirmation")
    assert "registration confirmation email send failed" in caplog.text
    assert "a@example.com" not in caplog.text


def _configure_smtp(
    monkeypatch,
    *,
    host: str = "smtp.example.com",
    port: int = 587,
    username: str = "",
    password: str = "",
    use_tls: bool = True,
    use_ssl: bool = False,
    email_from: str = "noreply@vidit.example",
) -> None:
    monkeypatch.setattr(settings, "email_provider", "smtp")
    monkeypatch.setattr(settings, "smtp_host", host)
    monkeypatch.setattr(settings, "smtp_port", port)
    monkeypatch.setattr(settings, "smtp_username", username)
    monkeypatch.setattr(settings, "smtp_password", password)
    monkeypatch.setattr(settings, "smtp_use_tls", use_tls)
    monkeypatch.setattr(settings, "smtp_use_ssl", use_ssl)
    monkeypatch.setattr(settings, "email_from", email_from)


def _mock_smtp_conn() -> MagicMock:
    conn = MagicMock()
    conn.__enter__.return_value = conn
    conn.__exit__.return_value = False
    conn.send_message.return_value = {}
    return conn


def test_smtp_starttls_sends_multipart_message_with_auth_and_headers(monkeypatch):
    _configure_smtp(monkeypatch, username="mailer", password="secret", use_tls=True, use_ssl=False)
    conn = _mock_smtp_conn()
    smtp_cls = MagicMock(return_value=conn)
    ssl_cls = MagicMock()
    monkeypatch.setattr(email.smtplib, "SMTP", smtp_cls)
    monkeypatch.setattr(email.smtplib, "SMTP_SSL", ssl_cls)

    message = email.one_click_unsubscribe(BUILDERS["new_follower"](), _ONE_CLICK)
    email.send(message)

    smtp_cls.assert_called_once_with("smtp.example.com", 587, timeout=email._SMTP_TIMEOUT_SECONDS)
    ssl_cls.assert_not_called()
    assert conn.ehlo.call_count == 2
    conn.starttls.assert_called_once()
    conn.login.assert_called_once_with("mailer", "secret")
    conn.send_message.assert_called_once()

    sent_msg, kwargs = conn.send_message.call_args.args[0], conn.send_message.call_args.kwargs
    assert isinstance(sent_msg, EmailMessage)
    assert kwargs == {"from_addr": "noreply@vidit.example", "to_addrs": [message.to]}
    assert sent_msg["From"] == "Vidit <noreply@vidit.example>"
    assert sent_msg["To"] == message.to
    assert sent_msg["Subject"] == message.subject
    assert sent_msg["List-Unsubscribe"] == f"<{_ONE_CLICK}>"
    assert sent_msg["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"

    plain_part = sent_msg.get_body(preferencelist=("plain",))
    html_part = sent_msg.get_body(preferencelist=("html",))
    assert plain_part is not None and plain_part.get_content().strip() == message.text.strip()
    assert html_part is not None and html_part.get_content().strip() == message.html.strip()


def test_smtp_implicit_ssl_skips_starttls_and_auth_when_username_empty(monkeypatch):
    _configure_smtp(monkeypatch, port=465, username="", password="", use_tls=True, use_ssl=True)
    conn = _mock_smtp_conn()
    smtp_cls = MagicMock()
    ssl_cls = MagicMock(return_value=conn)
    monkeypatch.setattr(email.smtplib, "SMTP", smtp_cls)
    monkeypatch.setattr(email.smtplib, "SMTP_SSL", ssl_cls)

    email.send(BUILDERS["password_reset"]())

    ssl_cls.assert_called_once()
    assert ssl_cls.call_args.args == ("smtp.example.com", 465)
    assert ssl_cls.call_args.kwargs["timeout"] == email._SMTP_TIMEOUT_SECONDS
    assert ssl_cls.call_args.kwargs["context"] is not None
    smtp_cls.assert_not_called()
    conn.ehlo.assert_called_once()
    conn.starttls.assert_not_called()
    conn.login.assert_not_called()
    conn.send_message.assert_called_once()


def test_smtp_plaintext_without_tls_or_ssl(monkeypatch):
    _configure_smtp(monkeypatch, port=25, use_tls=False, use_ssl=False)
    conn = _mock_smtp_conn()
    smtp_cls = MagicMock(return_value=conn)
    monkeypatch.setattr(email.smtplib, "SMTP", smtp_cls)

    email.send(BUILDERS["password_reset"]())

    smtp_cls.assert_called_once_with("smtp.example.com", 25, timeout=email._SMTP_TIMEOUT_SECONDS)
    conn.starttls.assert_not_called()
    conn.login.assert_not_called()
    conn.send_message.assert_called_once()


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        pytest.param({"host": ""}, "SMTP_HOST", id="missing-host"),
        pytest.param({"email_from": ""}, "EMAIL_FROM", id="missing-from"),
    ],
)
def test_smtp_fails_fast_on_missing_config(monkeypatch, overrides, match):
    _configure_smtp(monkeypatch, **overrides)
    smtp_cls = MagicMock()
    monkeypatch.setattr(email.smtplib, "SMTP", smtp_cls)

    with pytest.raises(email.EmailRejectedError, match=match):
        email.send(BUILDERS["password_reset"]())
    smtp_cls.assert_not_called()


def test_smtp_refusals_raise_rejected_without_leaking_recipient(monkeypatch):
    _configure_smtp(monkeypatch)
    recipient = "secret-user@example.com"
    message = email.password_reset_email(to=recipient, link=f"{BASE}/reset")

    conn = _mock_smtp_conn()
    conn.send_message.side_effect = smtplib.SMTPRecipientsRefused(
        {recipient: (550, b"5.1.1 User unknown")}
    )
    monkeypatch.setattr(email.smtplib, "SMTP", MagicMock(return_value=conn))
    with pytest.raises(email.EmailRejectedError) as refused:
        email.send(message)
    assert recipient not in str(refused.value)

    conn = _mock_smtp_conn()
    conn.login.side_effect = smtplib.SMTPAuthenticationError(535, b"Invalid credentials")
    monkeypatch.setattr(settings, "smtp_username", "mailer")
    monkeypatch.setattr(email.smtplib, "SMTP", MagicMock(return_value=conn))
    with pytest.raises(email.EmailRejectedError, match="535"):
        email.send(message)

    conn = _mock_smtp_conn()
    conn.starttls.side_effect = smtplib.SMTPNotSupportedError("STARTTLS extension not supported")
    monkeypatch.setattr(settings, "smtp_username", "")
    monkeypatch.setattr(email.smtplib, "SMTP", MagicMock(return_value=conn))
    with pytest.raises(email.EmailRejectedError):
        email.send(message)


def test_smtp_transport_errors_are_not_rejections(monkeypatch):
    _configure_smtp(monkeypatch)
    for exc in (TimeoutError("timed out"), smtplib.SMTPServerDisconnected("bye")):
        conn = _mock_smtp_conn()
        conn.send_message.side_effect = exc
        monkeypatch.setattr(email.smtplib, "SMTP", MagicMock(return_value=conn))
        with pytest.raises(email.EmailSendError) as caught:
            email.send(BUILDERS["password_reset"]())
        assert not isinstance(caught.value, email.EmailRejectedError)

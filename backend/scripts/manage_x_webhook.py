"""Manage the X Account Activity webhook: register, subscribe, inspect.

Operator tooling for the bot's webhook delivery path (``routers/webhooks``,
docs/ingestion.md). One-time setup against prod:

    uv run python scripts/manage_x_webhook.py register https://<api-host>/api/v1/webhooks/x
    uv run python scripts/manage_x_webhook.py subscribe <webhook_id>

then set ``X_WEBHOOK_ENABLED=true`` on the backend services. ``list`` /
``status`` inspect, ``revalidate`` re-runs the CRC after the endpoint failed a
check, ``delete`` removes the webhook.

Webhook CRUD is app-only (bearer token); ``subscribe`` and ``status`` sign with
the OAuth 1.0a user context (the subscription binds the bot account). Exits
non-zero on any upstream failure, body printed.
"""

import argparse
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).parent.parent))

from app.config import settings
from app.services.bot import bot_credentials
from app.services.x_api import webhook_bearer_request, webhook_user_request


def _require(*pairs: tuple[str, str]) -> None:
    missing = [name for name, value in pairs if not value]
    if missing:
        raise SystemExit(f"missing settings: {', '.join(missing)} (see backend/.env.example)")


def _bearer(method: str, path: str, json_body: dict[str, object] | None = None) -> tuple[int, str]:
    _require(("X_BOT_BEARER_TOKEN", settings.x_bot_bearer_token))
    return webhook_bearer_request(
        method,
        path,
        bearer_token=settings.x_bot_bearer_token,
        json_body=json_body,
    )


def _user_context(method: str, path: str) -> tuple[int, str]:
    _require(
        ("X_API_CONSUMER_KEY", settings.x_api_consumer_key),
        ("X_API_CONSUMER_SECRET", settings.x_api_consumer_secret),
        ("X_BOT_ACCESS_TOKEN", settings.x_bot_access_token),
        ("X_BOT_ACCESS_TOKEN_SECRET", settings.x_bot_access_token_secret),
    )
    return webhook_user_request(method, path, credentials=bot_credentials())


def _finish(result: tuple[int, str]) -> None:
    status_code, text = result
    body = text.strip() or "(empty body)"
    print(f"{status_code} {body}")
    if status_code >= 300:
        raise SystemExit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("register").add_argument("url", help="public webhook URL (must answer the CRC)")
    sub.add_parser("list")
    sub.add_parser("delete").add_argument("webhook_id")
    sub.add_parser("revalidate").add_argument("webhook_id")
    sub.add_parser("subscribe").add_argument("webhook_id")
    sub.add_parser("status").add_argument("webhook_id")
    args = parser.parse_args()

    if args.command == "register":
        _finish(_bearer("POST", "/webhooks", {"url": args.url}))
    elif args.command == "list":
        _finish(_bearer("GET", "/webhooks"))
    elif args.command == "delete":
        _finish(_bearer("DELETE", f"/webhooks/{args.webhook_id}"))
    elif args.command == "revalidate":
        _finish(_bearer("PUT", f"/webhooks/{args.webhook_id}"))
    elif args.command == "subscribe":
        _finish(
            _user_context("POST", f"/account_activity/webhooks/{args.webhook_id}/subscriptions/all")
        )
    elif args.command == "status":
        _finish(
            _user_context("GET", f"/account_activity/webhooks/{args.webhook_id}/subscriptions/all")
        )


if __name__ == "__main__":
    main()

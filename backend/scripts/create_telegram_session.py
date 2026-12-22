"""Sign in to the Telegram account that reads withheld post media, and print its session.

    uv run python scripts/create_telegram_session.py

Create ``api_id`` and ``api_hash`` at https://my.telegram.org/apps first. The printed
``TELEGRAM_SESSION`` grants full access to the account: store it as a secret, and create one
session per deployment, because Telegram revokes a session used from two addresses at once.
"""

import getpass

from telethon.sessions import StringSession
from telethon.sync import TelegramClient


def main() -> None:
    api_id = int(input("api_id: ").strip())
    api_hash = getpass.getpass("api_hash (hidden): ").strip()
    with TelegramClient(StringSession(), api_id, api_hash) as client:
        print(f"TELEGRAM_SESSION={client.session.save()}")


if __name__ == "__main__":
    main()

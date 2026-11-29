"""Seed local development data: mock admin account and synthetic archive detections.

Idempotent: promotes or creates ``admin@vidit.app`` and runs the detection
backfill pipeline over the committed synthetic X archive.
"""

import sys
import uuid
from pathlib import Path

from sqlalchemy.orm import Session

sys.path.append(str(Path(__file__).parent.parent))

from app.database import SessionLocal
from app.models.user import User
from app.services.auth import hash_password
from app.services.detection import backfill_from_archive

ARCHIVE = Path(__file__).parent.parent / "tests" / "data" / "synthetic_archive"
_ADMIN_EMAIL = "admin@vidit.app"
_ADMIN_USERNAME = "admin"
_ADMIN_PASSWORD = "admin"
_BACKFILL_HANDLE = "anademo"


def _ensure_mock_admin(db: Session) -> None:
    user = db.query(User).filter(User.email == _ADMIN_EMAIL).first()
    if user is not None:
        print(f"User {_ADMIN_EMAIL} already exists. Promoting to admin...")
        user.is_admin = True
        user.is_active = True
    else:
        print(f"Creating mock admin user: {_ADMIN_EMAIL} / {_ADMIN_PASSWORD}")
        user = User(
            id=uuid.uuid4(),
            username=_ADMIN_USERNAME,
            email=_ADMIN_EMAIL,
            password_hash=hash_password(_ADMIN_PASSWORD),
            is_admin=True,
            is_active=True,
        )
        db.add(user)
    db.commit()
    print("Mock admin ready at http://localhost:3000/login:")
    print(f"  Email: {_ADMIN_EMAIL}")
    print(f"  Password: {_ADMIN_PASSWORD}")


def _get_or_create_owner(db: Session) -> User:
    owner = db.query(User).filter(User.x_handle == _BACKFILL_HANDLE).first()
    if owner is not None:
        return owner
    owner = User(
        username="ana-demo",
        email="ana-demo@vidit.app",
        password_hash=hash_password("password123"),
        x_handle=_BACKFILL_HANDLE,
    )
    db.add(owner)
    db.commit()
    db.refresh(owner)
    return owner


def _seed_detections(db: Session) -> None:
    if not ARCHIVE.exists():
        raise FileNotFoundError(f"synthetic archive not found at {ARCHIVE}")
    owner = _get_or_create_owner(db)
    print(f"Backfilling detections from {ARCHIVE.name} as @{owner.x_handle}...")
    outcome = backfill_from_archive(db, owner=owner, archive_dir=ARCHIVE)
    print(
        f"Success: {len(outcome.created)} detected geolocation(s) created, "
        f"{len(outcome.updated)} updated, {len(outcome.skipped)} skipped."
    )


def main() -> None:
    db = SessionLocal()
    try:
        _ensure_mock_admin(db)
        _seed_detections(db)
    except Exception as exc:
        print(f"Error: {exc}")
        db.rollback()
        sys.exit(1)
    finally:
        db.close()


if __name__ == "__main__":
    main()

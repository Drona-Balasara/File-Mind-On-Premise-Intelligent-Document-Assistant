"""Create the first admin account.

Usage: uv run python -m app.seed_admin admin@example.com
The password is read from FILEMIND_ADMIN_PASSWORD, or prompted for when that is unset.
"""

import getpass
import os
import sys

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.audit import record
from app.core.config import get_settings
from app.core.security import hash_password
from app.models import Role, User
from app.schemas import UserCreate


def seed_admin(session: Session, email: str, password: str) -> bool:
    """Return False when the email already exists. Raises ValidationError on bad input."""
    body = UserCreate(email=email, password=password, role=Role.ADMIN)
    email = body.email.strip().lower()
    if session.scalar(select(User).where(User.email == email)):
        return False
    user = User(email=email, password_hash=hash_password(body.password), role=Role.ADMIN)
    session.add(user)
    session.flush()
    record(session, "user.seed_admin", actor_id=user.id, target=str(user.id))
    session.commit()
    return True


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    password = os.environ.get("FILEMIND_ADMIN_PASSWORD") or getpass.getpass("Admin password: ")
    engine = create_engine(get_settings().database_url, hide_parameters=True)  # a password hash
    with Session(engine) as session:
        created = seed_admin(session, sys.argv[1], password)
    print("Admin created." if created else "That email already exists; nothing changed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

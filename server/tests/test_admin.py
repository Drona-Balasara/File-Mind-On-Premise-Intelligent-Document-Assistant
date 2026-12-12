import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.models import AuditLog, Role
from app.seed_admin import seed_admin

USERS = "/api/admin/users"
NEW = {"email": "bob@corp.lan", "password": "long enough password"}


def test_admin_routes_need_auth_and_admin_role(client, make_user, login):
    make_user("ana@corp.lan")
    assert client.get(USERS).status_code == 401
    employee = login("ana@corp.lan")
    assert client.get(USERS, headers=employee).status_code == 403
    assert client.post(USERS, json=NEW, headers=employee).status_code == 403


def test_admin_creates_user_who_can_log_in(client, make_user, login, db):
    admin = make_user("root@corp.lan", Role.ADMIN)
    headers = login("root@corp.lan")

    r = client.post(USERS, json=NEW, headers=headers)
    assert r.status_code == 201
    assert r.json()["role"] == "employee"
    login(NEW["email"], NEW["password"])

    emails = [u["email"] for u in client.get(USERS, headers=headers).json()]
    assert emails == ["root@corp.lan", "bob@corp.lan"]
    entry = db.scalar(select(AuditLog).where(AuditLog.action == "user.create"))
    assert entry.actor_id == admin.id
    assert entry.detail == {"email": "bob@corp.lan", "role": "employee"}


def test_create_user_validates_input(client, make_user, login):
    make_user("root@corp.lan", Role.ADMIN)
    headers = login("root@corp.lan")
    assert client.post(USERS, json=NEW, headers=headers).status_code == 201
    dup = {**NEW, "email": "BOB@corp.lan"}
    assert client.post(USERS, json=dup, headers=headers).status_code == 409
    for bad in [
        {**NEW, "password": "short"},
        {**NEW, "email": "not-an-email"},
        {**NEW, "role": "superuser"},
    ]:
        assert client.post(USERS, json=bad, headers=headers).status_code == 422


def test_seed_admin_is_idempotent(client, db, login):
    assert seed_admin(db, "Root@corp.lan", "long enough password") is True
    assert seed_admin(db, "root@corp.lan", "another long password") is False
    headers = login("root@corp.lan", "long enough password")
    assert client.get(USERS, headers=headers).status_code == 200


@pytest.mark.parametrize("sql", ["UPDATE audit_log SET action = 'x'", "DELETE FROM audit_log"])
def test_audit_log_is_append_only(db, sql):
    db.add(AuditLog(action="test"))
    db.commit()
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(text(sql))
    db.rollback()

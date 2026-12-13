import pytest
from conftest import PASSWORD
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.api.auth import COOKIE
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


def _user_id(client, headers, email):
    return next(u["id"] for u in client.get(USERS, headers=headers).json() if u["email"] == email)


def test_admin_changes_role_and_turns_a_user_off_and_on(client, make_user, login, db):
    make_user("root@corp.lan", Role.ADMIN)
    make_user("ana@corp.lan")
    root = login("root@corp.lan")
    ana_id = _user_id(client, root, "ana@corp.lan")
    ana = login("ana@corp.lan")

    r = client.patch(f"{USERS}/{ana_id}", json={"role": "admin"}, headers=root)
    assert (r.status_code, r.json()["role"]) == (200, "admin")
    assert client.get(USERS, headers=ana).status_code == 200  # the role applies at once

    r = client.patch(f"{USERS}/{ana_id}", json={"is_active": False}, headers=root)
    assert r.json()["is_active"] is False
    assert client.get("/api/auth/me", headers=ana).status_code == 401  # signed out at once
    assert (
        client.post(
            "/api/auth/login", json={"email": "ana@corp.lan", "password": PASSWORD}
        ).status_code
        == 401
    )

    client.patch(f"{USERS}/{ana_id}", json={"is_active": True}, headers=root)
    login("ana@corp.lan")
    actions = [
        (e.detail) for e in db.scalars(select(AuditLog).where(AuditLog.action == "user.update"))
    ]
    assert actions == [
        {"role": {"from": "employee", "to": "admin"}},
        {"is_active": False},
        {"is_active": True},
    ]


def test_a_new_password_ends_the_users_sessions(client, make_user, login, db):
    make_user("root@corp.lan", Role.ADMIN)
    make_user("ana@corp.lan")
    root = login("root@corp.lan")
    ana_id = _user_id(client, root, "ana@corp.lan")
    ana = login("ana@corp.lan")  # the client now holds ana's refresh cookie

    new = "a brand new password"
    assert (
        client.patch(f"{USERS}/{ana_id}", json={"password": new}, headers=root).status_code == 200
    )
    assert client.post("/api/auth/refresh").status_code == 401  # her session is over
    assert client.get("/api/auth/me", headers=ana).status_code == 401  # and so is her access token
    assert (
        client.post(
            "/api/auth/login", json={"email": "ana@corp.lan", "password": PASSWORD}
        ).status_code
        == 401
    )
    assert client.get("/api/auth/me", headers=login("ana@corp.lan", new)).status_code == 200
    [entry] = db.scalars(select(AuditLog).where(AuditLog.action == "user.update"))
    assert entry.detail == {"password_reset": True}
    assert new not in str(entry.detail)


def test_a_reset_does_not_look_like_a_stolen_session(client, make_user, login, db):
    make_user("root@corp.lan", Role.ADMIN)
    make_user("ana@corp.lan")
    root = login("root@corp.lan")
    ana_id = _user_id(client, root, "ana@corp.lan")
    login("ana@corp.lan")
    phone = client.cookies.get(COOKIE)
    new = "a brand new password"
    client.patch(f"{USERS}/{ana_id}", json={"password": new}, headers=root)
    login("ana@corp.lan", new)  # her laptop signs in again

    # Her phone still holds the old cookie and refreshes a minute later, past the grace.
    db.execute(text("UPDATE refresh_tokens SET revoked_at = revoked_at - interval '1 minute'"))
    db.commit()
    old = client.post("/api/auth/refresh", headers={"Cookie": f"{COOKIE}={phone}"})
    assert old.status_code == 401
    assert client.post("/api/auth/refresh").status_code == 200  # the laptop stays signed in
    assert not db.scalars(select(AuditLog).where(AuditLog.action == "auth.refresh_reuse")).all()


def test_an_admin_cannot_lock_themselves_out(client, make_user, login):
    make_user("root@corp.lan", Role.ADMIN)
    root = login("root@corp.lan")
    me = _user_id(client, root, "root@corp.lan")
    for body in ({"role": "employee"}, {"is_active": False}):
        assert client.patch(f"{USERS}/{me}", json=body, headers=root).status_code == 409
    assert (
        client.patch(f"{USERS}/{me}", json={"password": "short"}, headers=root).status_code == 422
    )
    assert client.patch(f"{USERS}/{me}", json={"role": "boss"}, headers=root).status_code == 422
    missing = "00000000-0000-0000-0000-000000000000"
    assert (
        client.patch(f"{USERS}/{missing}", json={"role": "admin"}, headers=root).status_code == 404
    )


def test_only_admins_edit_users(client, make_user, login):
    make_user("root@corp.lan", Role.ADMIN)
    make_user("ana@corp.lan")
    root = login("root@corp.lan")
    me = _user_id(client, root, "root@corp.lan")
    ana = login("ana@corp.lan")
    assert client.patch(f"{USERS}/{me}", json={"is_active": False}, headers=ana).status_code == 403

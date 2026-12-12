import uuid

from sqlalchemy import select

from app.api.auth import COOKIE
from app.core.security import create_access_token
from app.models import AuditLog

ME = "/api/auth/me"


def actions(db) -> list[str]:
    db.expire_all()
    return list(db.scalars(select(AuditLog.action).order_by(AuditLog.id)))


def with_cookie(client, raw):
    """Send exactly this refresh cookie, not whatever the client jar holds."""
    client.cookies.clear()
    return {"Cookie": f"{COOKIE}={raw}"}


def test_login_sets_refresh_cookie_and_token_works(client, make_user, login, db):
    make_user("ana@corp.lan")
    headers = login("  ANA@corp.lan ")  # email is trimmed and case-insensitive
    cookie = client.cookies.get(COOKIE)
    assert cookie

    r = client.get(ME, headers=headers)
    assert r.status_code == 200
    assert r.json()["email"] == "ana@corp.lan"
    assert "password_hash" not in r.json()
    assert actions(db) == ["auth.login"]


def test_login_failures_are_401_and_audited(client, make_user, db):
    make_user("ana@corp.lan")
    make_user("old@corp.lan", active=False)
    for email, pw in [
        ("ana@corp.lan", "wrong password"),
        ("nobody@corp.lan", "correct horse battery"),
        ("old@corp.lan", "correct horse battery"),
    ]:
        r = client.post("/api/auth/login", json={"email": email, "password": pw})
        assert r.status_code == 401
        assert r.json()["detail"] == "Invalid email or password"
    assert actions(db) == ["auth.login_failed"] * 3


def test_me_rejects_missing_bad_and_expired_tokens(client, make_user):
    user = make_user("ana@corp.lan")
    expired = create_access_token(user.id, "test-secret-" + "x" * 32, minutes=-1)
    forged = create_access_token(user.id, "another-secret-" + "y" * 32, minutes=5)
    unknown = create_access_token(uuid.uuid4(), "test-secret-" + "x" * 32, minutes=5)

    assert client.get(ME).status_code == 401
    for token in ["garbage", expired, forged, unknown]:
        r = client.get(ME, headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 401, token


def test_deactivated_user_loses_access_at_once(client, make_user, login, db):
    user = make_user("ana@corp.lan")
    headers = login("ana@corp.lan")
    user.is_active = False
    db.commit()
    assert client.get(ME, headers=headers).status_code == 401
    assert client.post("/api/auth/refresh").status_code == 401


def test_refresh_rotates_the_token(client, make_user, login):
    make_user("ana@corp.lan")
    login("ana@corp.lan")
    first = client.cookies.get(COOKIE)

    r = client.post("/api/auth/refresh")
    assert r.status_code == 200
    second = client.cookies.get(COOKIE)
    assert second and second != first
    headers = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert client.get(ME, headers=headers).status_code == 200


def test_reused_refresh_token_revokes_the_whole_family(client, make_user, login, db):
    make_user("ana@corp.lan")
    login("ana@corp.lan")
    stolen = client.cookies.get(COOKIE)
    assert client.post("/api/auth/refresh").status_code == 200
    current = client.cookies.get(COOKIE)

    r = client.post("/api/auth/refresh", headers=with_cookie(client, stolen))
    assert r.status_code == 401
    # The legitimate, newest token is revoked too.
    r = client.post("/api/auth/refresh", headers=with_cookie(client, current))
    assert r.status_code == 401
    assert "auth.refresh_reuse" in actions(db)


def test_logout_revokes_refresh_token(client, make_user, login, db):
    make_user("ana@corp.lan")
    login("ana@corp.lan")
    raw = client.cookies.get(COOKIE)

    r = client.post("/api/auth/logout")
    assert r.status_code == 204
    assert not client.cookies.get(COOKIE)
    assert client.post("/api/auth/refresh", headers=with_cookie(client, raw)).status_code == 401
    assert actions(db)[:2] == ["auth.login", "auth.logout"]


def test_refresh_without_cookie_is_401(client):
    assert client.post("/api/auth/refresh").status_code == 401
    assert client.post("/api/auth/logout").status_code == 204

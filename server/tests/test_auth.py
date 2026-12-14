import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update

from app.api.auth import COOKIE, MAX_FAILS_PER_EMAIL
from app.core.config import get_settings
from app.core.security import create_access_token, hash_token, password_stamp
from app.models import AuditLog, RefreshToken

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
    secret = "test-secret-" + "x" * 32
    stamp = password_stamp(user.password_hash, secret)
    expired = create_access_token(user.id, stamp, secret, minutes=-1)
    forged = create_access_token(user.id, stamp, "another-secret-" + "y" * 32, minutes=5)
    unknown = create_access_token(uuid.uuid4(), stamp, secret, minutes=5)
    old_password = create_access_token(user.id, "0" * 16, secret, minutes=5)

    assert client.get(ME).status_code == 401
    for token in ["garbage", expired, forged, unknown, old_password]:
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


def test_signing_in_deletes_the_users_expired_refresh_tokens(client, make_user, login, db):
    make_user("ana@corp.lan")
    login("ana@corp.lan")
    db.execute(update(RefreshToken).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    db.commit()
    assert client.post("/api/auth/refresh").status_code == 401  # expired
    login("ana@corp.lan")  # the browser still sends the expired cookie
    assert db.scalar(select(func.count()).select_from(RefreshToken)) == 1  # only the new one


def test_reused_refresh_token_revokes_the_whole_family(client, make_user, login, db):
    make_user("ana@corp.lan")
    login("ana@corp.lan")
    stolen = client.cookies.get(COOKIE)
    assert client.post("/api/auth/refresh").status_code == 200
    current = client.cookies.get(COOKIE)
    # Move the rotation past the concurrent-refresh grace window.
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.token_hash == hash_token(stolen))
        .values(revoked_at=datetime.now(UTC) - timedelta(minutes=1))
    )
    db.commit()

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


def test_concurrent_refresh_does_not_log_the_user_out(client, make_user, login, db):
    make_user("ana@corp.lan")
    login("ana@corp.lan")
    first = client.cookies.get(COOKIE)
    assert client.post("/api/auth/refresh").status_code == 200
    second = client.cookies.get(COOKIE)

    # A second tab sends the just-rotated token: refused, but nothing else is revoked.
    assert client.post("/api/auth/refresh", headers=with_cookie(client, first)).status_code == 401
    assert client.post("/api/auth/refresh", headers=with_cookie(client, second)).status_code == 200
    assert "auth.refresh_reuse" not in actions(db)


def test_login_again_revokes_the_previous_refresh_token(client, make_user, login):
    make_user("ana@corp.lan")
    login("ana@corp.lan")
    old = client.cookies.get(COOKIE)
    login("ana@corp.lan")  # the client jar still sends the old cookie
    assert client.post("/api/auth/refresh", headers=with_cookie(client, old)).status_code == 401


def test_repeated_failures_throttle_login(client, make_user, db):
    make_user("ana@corp.lan")
    bad = {"email": "ana@corp.lan", "password": "wrong password"}
    for _ in range(MAX_FAILS_PER_EMAIL):
        assert client.post("/api/auth/login", json=bad).status_code == 401
    good = {**bad, "password": "correct horse battery"}
    r = client.post("/api/auth/login", json=good)
    assert r.status_code == 429
    assert r.headers["Retry-After"] == "900"
    assert actions(db).count("auth.login_failed") == MAX_FAILS_PER_EMAIL


def test_unusable_password_hash_is_a_normal_401(client, make_user, db):
    user = make_user("ana@corp.lan")
    user.password_hash = "!"  # e.g. a disabled password
    db.commit()
    r = client.post("/api/auth/login", json={"email": "ana@corp.lan", "password": "anything"})
    assert r.status_code == 401


def test_failures_from_one_address_throttle_every_email(client, make_user, monkeypatch):
    monkeypatch.setattr(get_settings(), "login_fails_per_ip", 3)
    make_user("ana@corp.lan")
    for name in ("x", "y", "z"):  # one failure each: under the per-email limit
        bad = {"email": f"{name}@corp.lan", "password": "wrong password"}
        assert client.post("/api/auth/login", json=bad).status_code == 401
    good = {"email": "ana@corp.lan", "password": "correct horse battery"}
    assert client.post("/api/auth/login", json=good).status_code == 429
    monkeypatch.setattr(get_settings(), "login_fails_per_ip", 0)  # 0: off
    assert client.post("/api/auth/login", json=good).status_code == 200

"""Rate limits: each user gets the configured number of costly requests a minute."""

from app.core.config import get_settings


def test_a_user_over_the_limit_waits_and_others_do_not(client, make_user, login, monkeypatch):
    monkeypatch.setattr(get_settings(), "rate_searches_per_minute", 2)
    make_user("ana@corp.lan")
    make_user("ben@corp.lan")
    ana, ben = login("ana@corp.lan"), login("ben@corp.lan")
    search = {"query": "travel policy"}
    for _ in range(2):
        assert client.post("/api/search", json=search, headers=ana).status_code == 200
    r = client.post("/api/search", json=search, headers=ana)
    assert r.status_code == 429
    assert r.json()["detail"].startswith("Too many searches in a minute. Try again in")
    assert 0 < int(r.headers["retry-after"]) <= 60
    assert client.post("/api/search", json=search, headers=ben).status_code == 200  # per user
    monkeypatch.setattr(get_settings(), "rate_searches_per_minute", 0)  # 0: no limit
    assert client.post("/api/search", json=search, headers=ana).status_code == 200


def test_every_costly_route_is_limited(client, make_user, login, monkeypatch):
    settings = get_settings()
    for name in ("questions", "uploads", "summaries"):
        monkeypatch.setattr(settings, f"rate_{name}_per_minute", 1)
    make_user("ana@corp.lan")
    ana = login("ana@corp.lan")
    doc = "/api/documents/00000000-0000-0000-0000-000000000000"
    calls = [
        lambda: client.post("/api/queries", json={"question": "Hotel limit?"}, headers=ana),
        lambda: client.post("/api/documents", files={"file": ("a.txt", b"x")}, headers=ana),
        lambda: client.post(f"{doc}/summary", headers=ana),
    ]
    for call in calls:
        call()  # the first may fail for other reasons (no worker, no document): it still counts
        assert call().status_code == 429

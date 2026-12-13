"""GET /metrics: off without a token, then Prometheus text for the scraper that sends it."""

import re

from app.core.config import get_settings
from app.models import Role

TOKEN = "scrape-me-" + "x" * 20


def value(text: str, series: str) -> float:
    match = re.search(rf"^{re.escape(series)} (\S+)$", text, re.MULTILINE)
    assert match, f"{series} not in /metrics"
    return float(match.group(1))


def test_metrics_need_their_token(client, monkeypatch):
    assert client.get("/metrics").status_code == 404  # off by default
    monkeypatch.setattr(get_settings(), "metrics_token", TOKEN)
    assert client.get("/metrics").status_code == 401
    wrong = {"Authorization": "Bearer wrong"}
    assert client.get("/metrics", headers=wrong).status_code == 401
    assert client.get("/metrics", headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 200


def test_metrics_show_the_queue_workers_and_requests(client, make_user, login, monkeypatch):
    monkeypatch.setattr(get_settings(), "metrics_token", TOKEN)
    make_user("root@corp.lan", Role.ADMIN)
    make_user("ana@corp.lan")
    admin, ana = login("root@corp.lan"), login("ana@corp.lan")
    token = client.post("/api/admin/workers", json={"name": "pc-1"}, headers=admin).json()["token"]
    beat = {"capabilities": ["EXTRACT"], "metrics": {}}
    client.post("/api/worker/heartbeat", json=beat, headers={"Authorization": f"Bearer {token}"})
    client.post("/api/documents", files={"file": ("a.txt", b"hello")}, headers=ana)
    client.get("/api/documents/00000000-0000-0000-0000-000000000000", headers=ana)
    client.get("/wp-login.php")  # a scanner's path

    text = client.get("/metrics", headers={"Authorization": f"Bearer {TOKEN}"}).text
    assert value(text, 'filemind_tasks{status="queued",type="EXTRACT"}') == 1
    assert value(text, 'filemind_queue_oldest_seconds{type="EXTRACT"}') >= 0
    assert value(text, 'filemind_workers{status="online"}') == 1
    assert value(text, 'filemind_documents{status="processing"}') == 1
    route = 'route="/api/documents/{document_id}"'
    assert value(text, f'filemind_http_requests_total{{method="GET",{route},status="404"}}') >= 1
    assert 'route="unmatched"' in text and "wp-login" not in text  # no series per random path

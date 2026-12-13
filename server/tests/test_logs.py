"""Every request has an id: in its response, and in every log line written while it runs."""

import io
import json
import logging

from app import logs


def test_each_request_gets_an_id_back(client):
    first = client.get("/api/health").headers["x-request-id"]
    second = client.get("/api/health").headers["x-request-id"]
    assert len(first) == 32 and first != second
    given = client.get("/api/health", headers={"X-Request-ID": "lb-7f3a.2"})
    assert given.headers["x-request-id"] == "lb-7f3a.2"  # a proxy's id is kept
    forged = client.get("/api/health", headers={"X-Request-ID": 'x" level=ERROR'})
    assert forged.headers["x-request-id"] != 'x" level=ERROR'  # but never one that forges lines


def test_log_lines_are_json_with_the_request_id(client):
    out = io.StringIO()
    handler = logging.StreamHandler(out)
    handler.addFilter(logs._RequestId())  # as logs.setup builds it
    handler.setFormatter(logs.JsonFormatter())
    access = logging.getLogger("app.access")
    access.addHandler(handler)
    try:
        client.get("/api/health", headers={"X-Request-ID": "req-1"})
    finally:
        access.removeHandler(handler)
    line = json.loads(out.getvalue().splitlines()[-1])
    assert line["request_id"] == "req-1"
    assert (line["method"], line["path"], line["status"]) == ("GET", "/api/health", 200)
    assert line["message"] == "GET /api/health 200" and line["ms"] >= 0

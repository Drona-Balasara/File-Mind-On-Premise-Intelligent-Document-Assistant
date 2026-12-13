"""Every request has an id: in its response, and in every log line written while it runs."""

import io
import json
import logging

from fastapi import FastAPI
from fastapi.testclient import TestClient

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
        client.get("/api/documents", headers={"X-Request-ID": "req-1"})  # 401: no token
    finally:
        access.removeHandler(handler)
    line = json.loads(out.getvalue().splitlines()[-1])
    assert line["request_id"] == "req-1"
    assert (line["method"], line["path"], line["status"]) == ("GET", "/api/documents", 401)
    assert line["message"] == "GET /api/documents 401" and line["ms"] >= 0


def test_polling_logs_only_its_errors(client, caplog):
    caplog.set_level(logging.DEBUG, logger="app.access")
    client.get("/api/health")  # Docker's health check
    client.post("/api/worker/heartbeat", json={})  # no token: 401
    client.get("/api/documents")  # no token: 401
    levels = {r.getMessage(): r.levelno for r in caplog.records if r.name == "app.access"}
    assert levels == {
        "GET /api/health 200": logging.DEBUG,
        "POST /api/worker/heartbeat 401": logging.INFO,
        "GET /api/documents 401": logging.INFO,
    }


def test_an_unhandled_error_keeps_its_request_id():
    app = FastAPI()
    app.add_middleware(logs.RequestLog)

    @app.get("/boom")
    def boom() -> None:
        raise RuntimeError("boom")

    out = io.StringIO()
    handler = logging.StreamHandler(out)
    handler.addFilter(logs._RequestId())
    handler.setFormatter(logs.JsonFormatter())
    errors = logging.getLogger("app.logs")
    errors.addHandler(handler)
    try:
        r = TestClient(app).get("/boom", headers={"X-Request-ID": "req-9"})
    finally:
        errors.removeHandler(handler)
    assert (r.status_code, r.headers["x-request-id"]) == (500, "req-9")
    line = json.loads(out.getvalue())
    assert line["request_id"] == "req-9" and "RuntimeError: boom" in line["error"]

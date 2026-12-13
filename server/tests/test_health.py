import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.main import app


def test_health_ok():
    r = TestClient(app).get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_database_errors_do_not_quote_document_text(client):
    # The error of a failed statement goes to the server log with its traceback.
    insert = text(
        "INSERT INTO chunks (document_id, chunk_index, page_start, page_end, text)"
        " VALUES (gen_random_uuid(), 0, 1, 1, :text)"  # no such document
    )
    with client.app.state.sessionmaker() as session, pytest.raises(DBAPIError) as error:
        session.execute(insert, {"text": "Salaries: Ana earns 95,000"})
    assert "95,000" not in str(error.value)

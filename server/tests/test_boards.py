import pytest

from app.models import Board
from tests.test_documents import DOCS, upload


@pytest.fixture
def ana(make_user, login):
    make_user("ana@corp.lan")
    return login("ana@corp.lan")


RECT = {"id": "r1", "type": "rectangle", "x": 10, "y": 20, "width": 100, "height": 50}


def test_a_new_board_is_empty_then_keeps_what_was_saved(client, ana):
    doc_id = upload(client, ana).json()["id"]
    r = client.get(f"{DOCS}/{doc_id}/board", headers=ana)
    assert r.status_code == 200
    assert r.json() == {"elements": [], "updated_at": None}

    r = client.put(f"{DOCS}/{doc_id}/board", json={"elements": [RECT]}, headers=ana)
    assert r.status_code == 200
    first = r.json()["updated_at"]
    assert first

    moved = {**RECT, "x": 99}
    two = {"elements": [moved, RECT | {"id": "r2"}], "base": first}
    assert client.put(f"{DOCS}/{doc_id}/board", json=two, headers=ana).status_code == 200
    r = client.get(f"{DOCS}/{doc_id}/board", headers=ana)
    assert [e["id"] for e in r.json()["elements"]] == ["r1", "r2"]
    assert r.json()["elements"][0]["x"] == 99
    assert r.json()["updated_at"] >= first


def test_a_save_from_an_older_version_is_refused(client, ana):
    """Two tabs open the same board: the one that saves second must not wipe the first."""
    doc_id = upload(client, ana).json()["id"]
    url = f"{DOCS}/{doc_id}/board"
    v1 = client.put(url, json={"elements": [RECT]}, headers=ana).json()["updated_at"]
    tab_a = client.put(url, json={"elements": [RECT, RECT | {"id": "a"}], "base": v1}, headers=ana)
    assert tab_a.status_code == 200
    tab_b = client.put(url, json={"elements": [RECT | {"id": "b"}], "base": v1}, headers=ana)
    assert tab_b.status_code == 409
    no_base = client.put(url, json={"elements": []}, headers=ana)  # as if never loaded
    assert no_base.status_code == 409
    assert [e["id"] for e in client.get(url, headers=ana).json()["elements"]] == ["r1", "a"]
    again = {"elements": [], "base": tab_a.json()["updated_at"]}  # tab A goes on saving
    assert client.put(url, json=again, headers=ana).status_code == 200


def test_only_the_owner_sees_or_draws_on_a_board(client, make_user, login, ana):
    doc_id = upload(client, ana).json()["id"]
    make_user("bo@corp.lan")
    bo = login("bo@corp.lan")
    assert client.get(f"{DOCS}/{doc_id}/board", headers=bo).status_code == 404
    r = client.put(f"{DOCS}/{doc_id}/board", json={"elements": [RECT]}, headers=bo)
    assert r.status_code == 404
    assert client.get(f"{DOCS}/{doc_id}/board").status_code == 401


def test_oversized_boards_are_refused(client, ana):
    doc_id = upload(client, ana).json()["id"]
    too_many = {"elements": [{"id": str(i)} for i in range(20_001)]}
    assert client.put(f"{DOCS}/{doc_id}/board", json=too_many, headers=ana).status_code == 422
    huge = {"elements": [{"id": "x", "text": "a" * (4 * 2**20)}]}
    assert client.put(f"{DOCS}/{doc_id}/board", json=huge, headers=ana).status_code == 413


def test_deleting_the_document_deletes_its_board(client, db, ana):
    doc_id = upload(client, ana).json()["id"]
    client.put(f"{DOCS}/{doc_id}/board", json={"elements": [RECT]}, headers=ana)
    assert client.delete(f"{DOCS}/{doc_id}", headers=ana).status_code == 204
    db.expire_all()
    assert db.get(Board, doc_id) is None

"""Load-aware scheduling: new work waits a moment for a clearly stronger idle worker."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update

from app import queue
from app.models import Capability, Role, Task
from app.scheduling import room

CLAIM = "/api/worker/tasks/claim"


def gpu(free_mb: int) -> dict:
    return {"gpus": [{"name": "GPU", "vram_total_mb": 12288, "vram_free_mb": free_mb}]}


@pytest.fixture
def worker(client, make_user, login):
    make_user("root@corp.lan", Role.ADMIN)
    admin = login("root@corp.lan")

    def _new(name: str, metrics: dict, caps=("GENERATE",)) -> dict[str, str]:
        token = client.post("/api/admin/workers", json={"name": name}, headers=admin).json()
        auth = {"Authorization": f"Bearer {token['token']}"}
        body = {"capabilities": list(caps), "metrics": metrics}
        assert client.post("/api/worker/heartbeat", json=body, headers=auth).status_code == 200
        return auth

    _new.admin = admin
    return _new


def claim(client, auth, caps=("GENERATE",)) -> int | None:
    r = client.post(CLAIM, json={"capabilities": list(caps)}, headers=auth)
    return None if r.status_code == 204 else r.json()["id"]


def add(db, n: int = 1, capability=Capability.GENERATE) -> list[int]:
    tasks = [queue.enqueue(db, capability, priority=0) for _ in range(n)]
    db.commit()
    return [t.id for t in tasks]


def test_a_new_task_waits_for_the_strongest_idle_worker(client, db, worker):
    small, big = worker("rtx3050", gpu(2500)), worker("rtx4090", gpu(18000))
    [first] = add(db)
    assert claim(client, small) is None  # left for the bigger GPU
    assert claim(client, big) == first


def test_more_work_than_stronger_workers_goes_to_everyone(client, db, worker):
    small, _big = worker("rtx3050", gpu(2500)), worker("rtx4090", gpu(18000))
    first, _second = add(db, 2)
    assert claim(client, small) == first  # the big GPU can take only one at a time


def test_a_task_that_waited_goes_to_any_worker(client, db, worker):
    small, _big = worker("rtx3050", gpu(2500)), worker("rtx4090", gpu(18000))
    [first] = add(db)
    old = datetime.now(UTC) - timedelta(seconds=10)
    db.execute(update(Task).where(Task.id == first).values(created_at=old))
    db.commit()
    assert claim(client, small) == first  # the big one may be stuck: do not wait forever


def test_only_idle_able_workers_are_waited_for(client, db, worker):
    small = worker("rtx3050", gpu(2500))
    big = worker("rtx4090", gpu(18000))
    worker("ocr-box", gpu(18000), caps=("OCR",))  # strong, but cannot answer
    add(db)
    assert claim(client, big) is not None  # the big one is busy now
    [second] = add(db)
    assert claim(client, small) == second  # neither the busy GPU nor the OCR box counts


def test_a_worker_without_the_chosen_model_is_not_waited_for(client, db, worker):
    small = worker("rtx3050", {**gpu(2500), "models": ["qwen3.5:4b"]})
    worker("rtx4090", {**gpu(18000), "models": ["llama3.1:8b"]})
    r = client.put("/api/admin/models/GENERATE", json={"tag": "qwen3.5:4b"}, headers=worker.admin)
    assert r.status_code == 200
    [first] = add(db)
    assert claim(client, small) == first


def test_near_equal_workers_do_not_wait_on_each_other(client, db, worker):
    one, _two = worker("pc-1", gpu(2500)), worker("pc-2", gpu(2900))
    [first] = add(db)
    assert claim(client, one) == first


def test_room_per_kind_of_work():
    assert room(gpu(2500), "GENERATE") == 2500
    mac = {"gpus": [], "os": "Darwin", "ram_available_mb": 20000}
    assert room(mac, "SUMMARIZE") == 20000  # its GPU shares the memory
    cpu_only = {"gpus": [], "os": "Windows", "ram_available_mb": 20000}
    assert room(cpu_only, "GENERATE") == 0  # the model would run on the CPU
    assert room({"cpu_count": 8, "cpu_percent": 25.0}, "OCR") == 6
    assert room({"cpu_count": "8", "gpus": "x"}, "OCR") == 0  # junk counts as nothing

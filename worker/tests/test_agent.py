import json
import ssl

import certifi
import httpx
import pytest
from conftest import make_pdf

from filemind_worker import capabilities, metrics, ollama
from filemind_worker.agent import Agent, TokenRejected, server_trust
from filemind_worker.capabilities import generate
from filemind_worker.config import Settings


class FakeServer:
    """Just enough of the Main Server's worker API, as an httpx transport."""

    def __init__(self, tasks=(), files=None, token="fmw_good"):
        self.tasks = list(tasks)
        self.files = files or {}
        self.token = token
        self.reports: list[tuple[int, str, dict]] = []
        self.heartbeats: list[dict] = []
        self.claims: list[dict] = []
        self.conflict_on_report = False
        self.complete_status = 204
        self.down_for = 0  # refuse this many connections first, like a server still booting
        self.chunks: dict[int, list[dict]] = {}
        self.ollama_models = ["nomic-embed-text:latest"]
        self.ollama_models.append("qwen3.5:4b")
        self.chat_pieces = ["You get ", "24 days ", "[1]."]
        self.ollama_calls: list[tuple[str, dict]] = []  # (path, body) for generate/chat
        self.prompt_gone = False
        self.prompt_queries: list[str] = []
        self.embedded: list[list[str]] = []  # texts Ollama was asked to embed, after warm-up

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.down_for:
            self.down_for -= 1
            raise httpx.ConnectError("connection refused", request=request)
        if request.url.host == "ollama":
            return self.ollama(request)
        if request.headers.get("Authorization") != f"Bearer {self.token}":
            return httpx.Response(401, json={"detail": "Invalid worker token"})
        path = request.url.path
        body = json.loads(request.content) if request.content else {}
        if path == "/api/worker/heartbeat":
            self.heartbeats.append(body)
            return httpx.Response(200, json={"state": "active", "lease_seconds": 60})
        if path == "/api/worker/tasks/claim":
            self.claims.append(body)
            return (
                httpx.Response(200, json=self.tasks.pop(0)) if self.tasks else httpx.Response(204)
            )
        if path.endswith("/prompt"):
            self.prompt_queries.append(request.url.query.decode())
            if self.prompt_gone:
                return httpx.Response(410, json={"detail": "This question no longer exists"})
            return httpx.Response(200, json={"messages": [{"role": "user", "content": "Q?"}]})
        if path.endswith("/chunks"):
            return httpx.Response(200, json={"chunks": self.chunks[int(path.split("/")[-2])]})
        if path.endswith("/file"):
            task_id = int(path.split("/")[-2])
            if task_id not in self.files:
                return httpx.Response(404)
            return httpx.Response(200, content=self.files[task_id])
        task_id, outcome = int(path.split("/")[-2]), path.split("/")[-1]
        if self.conflict_on_report:
            return httpx.Response(409)
        if outcome == "complete" and self.complete_status != 204:
            return httpx.Response(self.complete_status, text="Request body too large")
        self.reports.append((task_id, outcome, body))
        return httpx.Response(204)


def ollama_route(server: FakeServer, request: httpx.Request) -> httpx.Response:
    if request.url.path == "/api/tags":
        return httpx.Response(200, json={"models": [{"name": n} for n in server.ollama_models]})
    if request.url.path == "/api/show":
        model = json.loads(request.content)["model"]
        caps = ["completion", "thinking"] if model.startswith("qwen") else ["completion"]
        return httpx.Response(200, json={"capabilities": caps})
    if request.url.path in ("/api/generate", "/api/chat"):
        body = json.loads(request.content)
        server.ollama_calls.append((request.url.path, body))
        if request.url.path == "/api/generate":
            return httpx.Response(200, json={"done": True})
        lines = [json.dumps({"message": {"content": p}, "done": False}) for p in server.chat_pieces]
        lines.append(json.dumps({"message": {"content": ""}, "done": True}))
        return httpx.Response(200, content="\n".join(lines).encode())
    texts = json.loads(request.content)["input"]
    if texts != ["warm-up"]:
        server.embedded.append(texts)
    return httpx.Response(200, json={"embeddings": [[float(len(t))] * 768 for t in texts]})


FakeServer.ollama = ollama_route


def task(task_id: int, type_: str = "EXTRACT", payload: dict | None = None) -> dict:
    return {"id": task_id, "type": type_, "attempts": 1, "payload": payload or {}}


def make_agent(server: FakeServer, token: str = "fmw_good", caps: str = "EXTRACT") -> Agent:
    settings = Settings(
        server_url="http://server", token=token, capabilities=caps, ollama_url="http://ollama"
    )
    return Agent(settings, transport=httpx.MockTransport(server))


def test_idle_when_queue_is_empty():
    assert make_agent(FakeServer()).run_once() is False


def test_extract_task_runs_and_completes():
    pdf = make_pdf(["Hello from the worker agent"])
    server = FakeServer([task(7, payload={"filename": "a.pdf"})], files={7: pdf})
    assert make_agent(server).run_once() is True
    [(task_id, outcome, body)] = server.reports
    assert (task_id, outcome) == (7, "complete")
    assert "Hello from the worker agent" in body["result"]["pages"][0]["text"]


def test_bad_input_fails_without_retry():
    server = FakeServer([task(8, payload={"filename": "x.exe"})], files={8: b"MZ"})
    make_agent(server).run_once()
    [(_, outcome, body)] = server.reports
    assert outcome == "fail"
    assert body["retryable"] is False
    assert "unsupported file type" in body["error"]


def test_missing_file_fails_without_retry():
    server = FakeServer([task(9, payload={"filename": "a.pdf"})])
    make_agent(server).run_once()
    assert server.reports[0][2]["retryable"] is False


def test_unexpected_error_is_retryable(monkeypatch):
    def explode(payload, ctx):
        raise RuntimeError("GPU fell off the bus")

    monkeypatch.setitem(capabilities.HANDLERS, "BOOM", explode)
    server = FakeServer([task(10, "BOOM")])
    make_agent(server, caps="BOOM").run_once()
    [(_, outcome, body)] = server.reports
    assert (outcome, body) == ("fail", {"error": "GPU fell off the bus", "retryable": True})


def test_lost_lease_on_report_is_not_an_error():
    server = FakeServer([task(11, payload={"filename": "n.txt"})], files={11: b"hi"})
    server.conflict_on_report = True
    assert make_agent(server).run_once() is True


def test_rejected_token_raises():
    with pytest.raises(TokenRejected):
        make_agent(FakeServer(), token="fmw_revoked").heartbeat()


def test_heartbeat_reports_capabilities_metrics_and_running_task():
    server = FakeServer()
    agent = make_agent(server)
    agent._current = 42
    assert agent.heartbeat() == "active"
    [body] = server.heartbeats
    assert body["capabilities"] == ["EXTRACT"]
    assert body["running"] == [42]
    assert {"cpu_percent", "ram_total_mb", "ram_available_mb", "gpus", "os"} <= body[
        "metrics"
    ].keys()


def test_unknown_capability_is_refused_at_start():
    with pytest.raises(ValueError, match="no handler for capabilities: TRANSLATE"):
        make_agent(FakeServer(), caps="EXTRACT,TRANSLATE")


def test_run_stops_when_asked():
    server = FakeServer()
    agent = make_agent(server)
    agent.settings.poll_seconds = 0.01
    agent.stop.set()
    agent.run()  # returns at once: one heartbeat, no claims
    assert len(server.heartbeats) == 1


def test_metrics_without_gpu_still_report_cpu_and_ram(monkeypatch):
    monkeypatch.setattr(metrics, "gpus", lambda: [])
    m = metrics.collect()
    assert m["ram_total_mb"] > 0
    assert m["gpus"] == []


@pytest.mark.parametrize(("status", "retryable"), [(413, False), (500, True)])
def test_refused_result_is_reported_as_failure(status, retryable):
    server = FakeServer([task(12, payload={"filename": "n.txt"})], files={12: b"hi"})
    server.complete_status = status
    make_agent(server).run_once()
    [(_, outcome, body)] = server.reports
    assert outcome == "fail"
    assert body["retryable"] is retryable
    assert f"HTTP {status}" in body["error"]


def test_waits_for_a_server_that_is_still_booting():
    server = FakeServer()
    server.down_for = 2
    agent = make_agent(server)
    agent.settings.poll_seconds = 0.01
    original = agent.heartbeat

    def heartbeat_then_stop():
        state = original()
        agent.stop.set()  # end the run once connected
        return state

    agent.heartbeat = heartbeat_then_stop
    agent.run()
    assert len(server.heartbeats) == 1


def test_heartbeat_thread_survives_unexpected_errors(monkeypatch):
    server = FakeServer()
    agent = make_agent(server)
    agent.settings.heartbeat_seconds = 0.01
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise ValueError("proxy sent HTML")
        agent._exited.set()
        return "active"

    monkeypatch.setattr(agent, "heartbeat", flaky)
    agent._heartbeat_loop()
    assert len(calls) == 2  # kept going after the error


def test_consecutive_tasks_on_one_file_download_it_once():
    sha = "a" * 64
    payload = {"filename": "n.txt", "file_sha256": sha}
    server = FakeServer([task(20, payload=payload), task(21, payload=payload)], files={20: b"hi"})
    agent = make_agent(server)
    agent.run_once()
    agent.run_once()  # task 21 has no file on the server: served from the cache
    assert [outcome for _, outcome, _ in server.reports] == ["complete", "complete"]


def embed_task(task_id: int, **payload) -> dict:
    base = {"model": "nomic-embed-text", "prefix": "search_document: "}
    return task(task_id, "EMBED", {**base, **payload})


def test_embed_document_chunks_with_prefix():
    server = FakeServer([embed_task(30, chunk_ids=[5, 6])])
    server.chunks[30] = [{"id": 5, "text": "alpha"}, {"id": 6, "text": "beta gamma"}]
    make_agent(server, caps="EMBED").run_once()
    assert server.embedded == [["search_document: alpha", "search_document: beta gamma"]]
    [(_, outcome, body)] = server.reports
    assert outcome == "complete"
    assert body["result"]["model"] == "nomic-embed-text"
    assert [len(v) for v in body["result"]["embeddings"]] == [768, 768]


def test_embed_query_texts_without_fetching_chunks():
    server = FakeServer([embed_task(31, prefix="search_query: ", texts=["leave policy?"])])
    make_agent(server, caps="EMBED").run_once()
    assert server.embedded == [["search_query: leave policy?"]]


def test_embed_refuses_to_start_without_the_model():
    server = FakeServer()
    server.ollama_models = ["llama3.1:8b"]
    with pytest.raises(ValueError, match="ollama pull nomic-embed-text"):
        make_agent(server, caps="EMBED")


def test_embed_refuses_to_start_when_ollama_is_down():
    def down(request):
        raise httpx.ConnectError("refused", request=request)

    settings = Settings(server_url="http://s", token="t", capabilities="EMBED")
    with pytest.raises(ValueError, match="Ollama is not reachable"):
        Agent(settings, transport=httpx.MockTransport(down))


def test_embed_model_is_loaded_at_startup_and_kept_loaded():
    server = FakeServer()
    bodies = []
    original = FakeServer.ollama

    def spy(self, request):
        if request.url.path == "/api/embed":
            bodies.append(json.loads(request.content))
        return original(self, request)

    FakeServer.ollama = spy
    try:
        make_agent(server, caps="EMBED")
    finally:
        FakeServer.ollama = original
    assert [(b["input"], b["keep_alive"]) for b in bodies] == [(["warm-up"], -1)]


def test_generate_streams_progress_then_completes(monkeypatch):
    monkeypatch.setattr(generate, "PROGRESS_SECONDS", 0)
    server = FakeServer([task(40, "GENERATE", {"query_id": "q1"})])
    make_agent(server, caps="GENERATE").run_once()
    progress = [b["answer"] for (_, outcome, b) in server.reports if outcome == "progress"]
    assert progress == ["You get ", "You get 24 days ", "You get 24 days [1]."]
    assert server.reports[-1] == (
        40,
        "complete",
        {"result": {"model": "qwen3.5:4b", "answer": "You get 24 days [1]."}},
    )
    # Loaded at start with the same options the chat uses, so Ollama never reloads it.
    (load_path, load), (chat_path, chat) = server.ollama_calls
    assert (load_path, chat_path) == ("/api/generate", "/api/chat")
    assert load["options"] == chat["options"] == {"num_ctx": 16384, "num_predict": 4096}
    assert chat["messages"] == [{"role": "user", "content": "Q?"}]
    assert chat["think"] is True
    assert server.prompt_queries == ["max_chars=36864"]  # (16384 - 4096) tokens * 3 chars


def test_summarize_writes_without_thinking():
    server = FakeServer([task(44, "SUMMARIZE", {"summary_id": "s", "part": 0})])
    make_agent(server, caps="SUMMARIZE").run_once()
    assert server.reports == [
        (44, "complete", {"result": {"model": "qwen3.5:4b", "summary": "You get 24 days [1]."}})
    ]
    (_, chat) = server.ollama_calls[-1]
    assert chat["think"] is False
    assert chat["options"] == {"num_ctx": 16384, "num_predict": 4096}
    assert server.prompt_queries == ["max_chars=36864"]


def test_generate_stops_when_the_asker_stops_even_while_the_model_thinks(monkeypatch):
    monkeypatch.setattr(generate, "PROGRESS_SECONDS", 0)
    server = FakeServer([task(43, "GENERATE", {"query_id": "q"})])
    server.chat_pieces = ["", "", "never written"]  # thinking steps carry no answer text
    server.conflict_on_report = True  # the asker pressed Stop: the task is no longer ours
    posts = []
    real = server.__call__

    def spy(request):
        if request.url.path.startswith("/api/worker/tasks/43/"):
            posts.append((request.url.path.split("/")[-1], json.loads(request.content or b"{}")))
        return real(request)

    agent = Agent(
        Settings(
            server_url="http://server",
            token="fmw_good",
            capabilities="GENERATE",
            ollama_url="http://ollama",
        ),
        transport=httpx.MockTransport(spy),
    )
    assert agent.run_once() is True
    # Stopped at the first check-in, during thinking; no failure is reported.
    assert [p for p in posts if p[0] != "prompt"] == [("progress", {"answer": ""})]


def test_generate_for_a_deleted_question_fails_permanently():
    server = FakeServer([task(41, "GENERATE", {"query_id": "gone"})])
    server.prompt_gone = True
    make_agent(server, caps="GENERATE").run_once()
    [(_, outcome, body)] = server.reports
    assert (outcome, body["retryable"]) == ("fail", False)


def test_generate_refuses_to_start_without_its_model():
    server = FakeServer()
    server.ollama_models = ["nomic-embed-text:latest"]
    with pytest.raises(ValueError, match="ollama pull qwen3.5:4b"):
        make_agent(server, caps="GENERATE")


def test_generate_refuses_a_context_too_small_for_the_prompt():
    settings = Settings(
        server_url="http://s",
        token="t",
        capabilities="GENERATE",
        ollama_url="http://ollama",
        generation_num_ctx=4096,
        generation_max_tokens=4096,
    )
    with pytest.raises(ValueError, match="raise FILEMIND_WORKER_GENERATION_NUM_CTX"):
        Agent(settings, transport=httpx.MockTransport(FakeServer()))


def test_generate_with_no_answer_fails_without_retries():
    server = FakeServer([task(42, "GENERATE", {"query_id": "q"})])
    server.chat_pieces = []  # the model spent every token thinking
    make_agent(server, caps="GENERATE").run_once()
    [(_, outcome, body)] = server.reports
    assert (outcome, body["retryable"]) == ("fail", False)
    assert "used all its tokens thinking" in body["error"]


def test_thinking_on_a_model_that_cannot_think_is_refused_at_start():
    server = FakeServer()
    server.ollama_models.append("llama3.2:3b")
    settings = Settings(
        server_url="http://server",
        token="fmw_good",
        capabilities="GENERATE",
        ollama_url="http://ollama",
        generation_model="llama3.2:3b",
    )
    with pytest.raises(ValueError, match="GENERATION_THINK=false"):
        Agent(settings, transport=httpx.MockTransport(server))


def test_a_worker_with_ollama_says_which_models_it_has():
    server = FakeServer()
    agent = make_agent(server, caps="EMBED,GENERATE")
    agent.run_once()
    have = ["nomic-embed-text:latest", "qwen3.5:4b", "nomic-embed-text"]
    assert server.claims[-1]["models"] == have
    server.ollama_models.append("llama3.2:3b")  # an admin pulled a model
    agent.heartbeat()
    assert server.heartbeats[-1]["metrics"]["models"] == [*have[:2], "llama3.2:3b", have[2]]
    agent.run_once()
    assert "llama3.2:3b" in server.claims[-1]["models"]

    extract = FakeServer()
    make_agent(extract).run_once()
    assert "models" not in extract.claims[-1]


def test_a_heartbeat_goes_out_even_when_ollama_does_not_answer(monkeypatch):
    server = FakeServer()
    agent = make_agent(server, caps="EMBED")
    agent.heartbeat()
    have = server.heartbeats[-1]["metrics"]["models"]
    waits = []

    def stuck(timeout=None):
        waits.append(timeout)
        raise httpx.ReadTimeout("Ollama is busy loading a model")

    monkeypatch.setattr(ollama, "models", stuck)
    agent.heartbeat()
    monkeypatch.setattr(ollama, "models", lambda timeout=None: {}["models"])  # an odd reply
    agent.heartbeat()
    # Both beats went out with the last list Ollama gave, after a short wait at most.
    assert [h["metrics"]["models"] for h in server.heartbeats[-2:]] == [have, have]
    assert waits == [5]


def test_generate_uses_the_model_the_task_names():
    server = FakeServer([task(43, "GENERATE", {"query_id": "q", "model": "llama3.2:3b"})])
    server.ollama_models.append("llama3.2:3b")
    make_agent(server, caps="GENERATE").run_once()
    path, body = server.ollama_calls[-1]
    # llama3.2 cannot think: it answers without thinking instead of failing.
    assert (path, body["model"], body["think"]) == ("/api/chat", "llama3.2:3b", False)
    [(_, outcome, report)] = server.reports
    assert (outcome, report["result"]["model"]) == ("complete", "llama3.2:3b")


def test_the_server_certificate_can_be_trusted_from_a_ca_file():
    # Caddy's own CA (tls internal) is in no trust store: the worker loads its root.crt.
    bundle = certifi.where()  # any file of PEM certificates
    plain = Settings(server_url="https://s", token="t")
    assert server_trust(plain) is True  # the usual CAs
    context = server_trust(Settings(server_url="https://s", token="t", ca_file=bundle))
    loaded = {c["serialNumber"] for c in context.get_ca_certs()}
    assert loaded and context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname

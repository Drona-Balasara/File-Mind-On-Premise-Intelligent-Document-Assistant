"""Compare Ollama and llama.cpp's llama-server on the same model, prompt and settings.

Both get the same raw prompt in Qwen's chat format, with thinking off, the same context size
and greedy sampling, so they process the same tokens. Each run starts the prompt with its own
number, so neither server can reuse the last run's prompt cache. Reported per run: time to
first token as a client sees it, and the server's own prompt and generation speeds. After the
runs, the GPU memory in use (nvidia-smi), so run one server at a time.

    cd worker
    uv run python ../scripts/bench_llm.py ollama http://127.0.0.1:11434 --model qwen3.5:4b
    uv run python ../scripts/bench_llm.py llama http://127.0.0.1:8090
"""

import argparse
import json
import shutil
import statistics
import subprocess
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
SYSTEM = (
    "You are File Mind, an assistant that answers questions about the user's own documents. "
    "Answer using only the numbered sources below, and cite them like [1]."
)
QUESTION = "How do workers get their tasks, and what happens to a task when its worker crashes?"


def prompt(run: int, chars: int) -> str:
    source = (ROOT / "README.md").read_text(encoding="utf-8")[:chars]
    user = f"Sources:\n\n[1] README.md:\n{source}\n\nQuestion: {QUESTION}"
    return (
        f"<|im_start|>system\nRun {run}. {SYSTEM}<|im_end|>\n"
        f"<|im_start|>user\n{user}<|im_end|>\n"
        "<|im_start|>assistant\n<think>\n\n</think>\n\n"
    )


def ollama(client: httpx.Client, model: str, text: str, ctx: int, tokens: int) -> dict:
    body = {
        "model": model,
        "prompt": text,
        "raw": True,
        "stream": True,
        "keep_alive": -1,
        "options": {"num_ctx": ctx, "num_predict": tokens, "temperature": 0, "seed": 1},
    }
    start, first = time.perf_counter(), None
    with client.stream("POST", "/api/generate", json=body) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            part = json.loads(line)
            if first is None and part.get("response"):
                first = time.perf_counter() - start
            if part.get("done"):
                return {
                    "ttft": first,
                    "prompt_n": part["prompt_eval_count"],
                    "prompt_tps": part["prompt_eval_count"] / part["prompt_eval_duration"] * 1e9,
                    "gen_n": part["eval_count"],
                    "gen_tps": part["eval_count"] / part["eval_duration"] * 1e9,
                }
    raise RuntimeError("Ollama ended the stream early")


def llama(client: httpx.Client, model: str, text: str, ctx: int, tokens: int) -> dict:
    body = {"prompt": text, "n_predict": tokens, "temperature": 0, "seed": 1, "stream": True}
    start, first = time.perf_counter(), None
    with client.stream("POST", "/completion", json=body) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if not line.startswith("data: "):
                continue
            part = json.loads(line[len("data: ") :])
            if first is None and part.get("content"):
                first = time.perf_counter() - start
            if part.get("stop"):
                t = part["timings"]
                return {
                    "ttft": first,
                    "prompt_n": t["prompt_n"],
                    "prompt_tps": t["prompt_per_second"],
                    "gen_n": t["predicted_n"],
                    "gen_tps": t["predicted_per_second"],
                }
    raise RuntimeError("llama-server ended the stream early")


def vram_mb() -> str:
    smi = shutil.which("nvidia-smi")
    if smi is None:
        return "unknown"
    query = [smi, "--query-gpu=memory.used", "--format=csv,noheader,nounits"]
    out = subprocess.run(query, capture_output=True, text=True, check=False)  # noqa: S603 - fixed args
    return out.stdout.strip()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("runtime", choices=["ollama", "llama"])
    parser.add_argument("url")
    parser.add_argument("--model", default="", help="Ollama's model tag")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--ctx", type=int, default=16384)
    parser.add_argument("--tokens", type=int, default=256, help="tokens to generate")
    parser.add_argument("--chars", type=int, default=12000, help="README characters as source")
    args = parser.parse_args()
    call = ollama if args.runtime == "ollama" else llama
    with httpx.Client(base_url=args.url, timeout=600) as client:
        call(client, args.model, prompt(0, args.chars), args.ctx, args.tokens)  # load and warm up
        runs = []
        for run in range(1, args.runs + 1):
            r = call(client, args.model, prompt(run, args.chars), args.ctx, args.tokens)
            runs.append(r)
            print(
                f"run {run}: first token {r['ttft']:.2f} s, prompt {r['prompt_n']} tokens at "
                f"{r['prompt_tps']:.0f}/s, {r['gen_n']} tokens at {r['gen_tps']:.1f}/s",
                flush=True,
            )
    median = {k: statistics.median(r[k] for r in runs) for k in ("ttft", "prompt_tps", "gen_tps")}
    print(
        f"median: first token {median['ttft']:.2f} s, prompt {median['prompt_tps']:.0f} tok/s, "
        f"generation {median['gen_tps']:.1f} tok/s, GPU memory in use {vram_mb()} MB"
    )


if __name__ == "__main__":
    main()

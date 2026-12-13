# llama.cpp vs Ollama on the RTX 3050

**Decision: File Mind keeps Ollama.** On the same model, prompt and settings, llama.cpp's own server was about 4% faster than Ollama. Ollama already runs this model on a bundled llama.cpp server. Switching would mean a new worker client, one server per model (chat and embeddings), and managing GGUF files by hand on every PC. That is not worth 2 tokens a second.

One setting is worth taking from this test: `OLLAMA_KV_CACHE_TYPE=q8_0`. It saved about 190 MiB of VRAM on a 6 GB GPU, at no cost in speed.

## Setup

- **PC:** RTX 3050 6 GB Laptop GPU, driver 610.74, Windows 11.
- **Model:** qwen3.5:4b, Q4_K_M. Both runtimes loaded the same GGUF file: the one Ollama had already pulled. llama.cpp loaded only the language model, not the vision projector.
- **Runtimes:**
  - Ollama 0.40.22.
  - llama.cpp build b13171, the official Windows CUDA 13.5 release.
- **Prompt:** a question about File Mind's README, with 12,000 characters of it as the source.
  - Both runtimes got the same raw prompt in Qwen's chat format, with thinking off. Both turned it into the same 2,655 tokens.
  - Each run starts with its own number, so no run reuses the last one's prompt cache.
- **Settings:** a 16,384-token context, all layers on the GPU, greedy sampling, and at most 256 new tokens. The model ended its answer after 69 to 100 tokens.
- **Runs:** one warm-up run, then the median of 5. One runtime was loaded at a time.

`scripts/bench_llm.py` runs the test. Its docstring has the commands.

## Results

| Runtime and settings | First token | Prompt | Generation | VRAM for the model |
|---|---|---|---|---|
| Ollama, default (flash attention auto, f16 KV cache) | 1.62 s | 1,707 tok/s | 41.9 tok/s | 3,391 MiB (Ollama's figure) |
| Ollama, `OLLAMA_FLASH_ATTENTION=1`, `OLLAMA_KV_CACHE_TYPE=q8_0` | 1.57 s | 1,748 tok/s | 43.0 tok/s | 3,203 MiB (Ollama's figure) |
| llama.cpp, `-ngl 99 -c 16384` | 1.64 s | 1,681 tok/s | 42.7 tok/s | about 3,390 MiB (nvidia-smi) |
| llama.cpp, plus `-fa on -ctk q8_0 -ctv q8_0` | 1.56 s | 1,749 tok/s | 44.9 tok/s | about 3,235 MiB (nvidia-smi) |

- **First token:** what a client waits for. It includes reading the 2,655-token prompt.
- **Prompt and generation speeds:** each server's own timings.
- **Ollama's VRAM:** what `/api/ps` reports.
- **llama.cpp's VRAM:** the rise in nvidia-smi's memory in use over the idle GPU. The idle figure moved between 771 and 1,157 MiB, because this laptop's GPU also drives its display. So treat differences under about 200 MiB as noise.

## What it means

- **Speed:** the best settings of each runtime are within 5% of each other: 44.9 against 43.0 tokens a second. Prompt reading and the first token are the same.
- **Flash attention:** default Ollama already turns it on for this model. Its log says "flash attention is enabled" even with `OLLAMA_FLASH_ATTENTION` unset.
- **KV cache:** a q8_0 cache is the only setting that matters here. It frees room on a 6 GB card, which can then hold a longer context or the embedding model beside the chat model.
- **Thinking:** the slow part of an answer is thinking, not the runtime. With thinking on, qwen3.5:4b can spend its whole 4,096-token budget before it writes a word, as the v0.10 live test saw once. Switching off thinking (`FILEMIND_WORKER_GENERATION_THINK=false`) changes the first word from tens of seconds to under 2 s. A runtime switch cannot do that.

## Not tested

- **A second, stronger PC:** none was available during this test.
- **llama.cpp's other strengths:** speculative decoding, and its router mode for several models in one server. Neither would remove the cost of switching.

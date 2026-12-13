# Set up a worker

A worker is a PC that does File Mind's work. Each worker runs the kinds of work its hardware suits:

| Capability | What it does | What the PC needs |
|---|---|---|
| `EXTRACT` | Reads the text of PDF, Word, text, Markdown and CSV files | Nothing more |
| `OCR` | Reads scans and photos | [Tesseract](#tesseract-for-ocr) |
| `EMBED` | Turns text into vectors, for search | [Ollama](#ollama-for-embed-generate-and-summarize), with `nomic-embed-text` |
| `GENERATE` | Writes answers to questions | Ollama, with a chat model |
| `SUMMARIZE` | Writes summaries of documents | Ollama, with a chat model |

Model work wants a GPU: an NVIDIA card on Windows, or Apple silicon on a Mac. One PC can do everything, and the [server](server.md) PC can be a worker too.

## 1. Register the worker

On File Mind's admin Workers page, add a worker with a name for the PC. Copy its token: it shows only once. If it is lost, New token makes another one.

## 2. Install File Mind's worker

**Windows** (PowerShell):

```powershell
winget install --id Git.Git -e
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
git clone <this repository's URL> C:\filemind
cd C:\filemind\worker
uv sync
copy .env.example .env
```

**macOS** (Terminal):

```sh
xcode-select --install          # git
curl -LsSf https://astral.sh/uv/install.sh | sh
git clone <this repository's URL> ~/filemind
cd ~/filemind/worker
uv sync
cp .env.example .env
```

`uv sync` also downloads Python 3.12 when the PC does not have it.

## 3. Install what the capabilities need

### Tesseract, for OCR

- **Windows:** the installer from [UB Mannheim](https://github.com/UB-Mannheim/tesseract/wiki). The worker finds it in its default folder.
- **macOS:** `brew install tesseract`.

For text in other languages, install their language data. Then set `FILEMIND_WORKER_OCR_LANG`, such as `eng+hin`.

### Ollama, for EMBED, GENERATE and SUMMARIZE

Install [Ollama](https://ollama.com): the installer on Windows, the app on macOS. Then pull the models:

```sh
ollama pull nomic-embed-text    # EMBED: every worker must use this same model
ollama pull qwen3.5:4b          # GENERATE and SUMMARIZE: or a bigger model on a bigger GPU
```

Set `OLLAMA_KV_CACHE_TYPE=q8_0` for Ollama. It saves VRAM at no cost in speed ([benchmark](../benchmarks/llama-cpp-vs-ollama.md)). Quit Ollama and start it again afterwards:

- **Windows:** `setx OLLAMA_KV_CACHE_TYPE q8_0`
- **macOS:** `launchctl setenv OLLAMA_KV_CACHE_TYPE q8_0`

## 4. Write the settings

Edit `worker/.env`. [`.env.example`](../../worker/.env.example) explains every setting. These four matter:

| Setting | What to put |
|---|---|
| `FILEMIND_WORKER_SERVER_URL` | `https://<FILEMIND_HOST>`, the address people use for File Mind |
| `FILEMIND_WORKER_TOKEN` | The token from step 1 |
| `FILEMIND_WORKER_CAPABILITIES` | What this PC runs, such as `EXTRACT,OCR,EMBED,GENERATE,SUMMARIZE` |
| `FILEMIND_WORKER_CA_FILE` | The path of `filemind-root.crt`, copied from the server ([how](server.md#trust-the-certificate)) |

The worker's HTTPS client trusts its own list of certificate authorities, not the PC's. That is why it needs the CA file even on a PC that trusts File Mind's certificate.

`worker/.env` holds the token: keep it on this PC.

## 5. Run it

```sh
uv run python -m filemind_worker
```

The Workers page shows the PC online within seconds. To stop it, press Ctrl+C once to finish the current task first, or twice to stop now. A task stopped half way goes back to the queue, and another worker runs it.

## 6. Start it with the PC (optional)

**Windows:** a Task Scheduler task that starts the worker when you sign in, with its log in `worker.log`:

```powershell
schtasks /Create /TN "File Mind worker" /SC ONLOGON /TR "cmd /c cd /d C:\filemind\worker && %USERPROFILE%\.local\bin\uv.exe run python -m filemind_worker >> worker.log 2>&1"
```

**macOS:** a LaunchAgent. Save this as `~/Library/LaunchAgents/lan.filemind.worker.plist`, with your user name in the paths:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>lan.filemind.worker</string>
  <key>ProgramArguments</key>
  <array>
    <string>/Users/you/.local/bin/uv</string>
    <string>run</string><string>python</string><string>-m</string><string>filemind_worker</string>
  </array>
  <key>WorkingDirectory</key><string>/Users/you/filemind/worker</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>/Users/you/filemind/worker/worker.log</string>
  <key>StandardErrorPath</key><string>/Users/you/filemind/worker/worker.log</string>
</dict>
</plist>
```

Then load it with `launchctl load ~/Library/LaunchAgents/lan.filemind.worker.plist`.

Stopping a scheduled worker ends it at once, like pressing Ctrl+C twice. Its task goes back to the queue when its lease runs out, after about a minute.

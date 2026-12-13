# Architecture

Two drawings of File Mind. Each `.excalidraw` file is the source: open it in an Excalidraw editor, such as [excalidraw.com](https://excalidraw.com), and edit it there. Then run `npm run diagrams` in `web/` to redraw the SVG beside it.

## What runs where

![The server PC runs Caddy, the API, Postgres and a files volume in Docker. Browsers and Prometheus reach Caddy over HTTPS. Worker PCs pull tasks from Caddy over HTTPS and run Ollama and Tesseract locally.](deployment.svg)

- **The server PC** runs everything stateful, in Docker:
  - **Caddy** serves the web app over HTTPS. It sends `/api` and `/metrics` to the API.
  - **The API** signs people in and checks who may see what, inside every search too. It decides which worker gets which task.
  - **Postgres with pgvector** holds the documents' text and vectors, the history, and the task queue. File Mind needs no other database or message broker.
  - **The files volume** holds the uploads.
- **Browsers** reach only Caddy. So does **Prometheus**, with its token, when you use it.
- **Worker PCs** pull tasks from the server over HTTPS. They run the models in Ollama and OCR in Tesseract on their own hardware. The server never calls a worker, and workers never talk to browsers.

## How work flows

![Three rows of steps, coloured by who does each one. A document: upload, extract, chunk, embed, ready. A question: embed the question, search the asker's own documents, generate the answer, which streams in with citations. A summary: parts summarized on several PCs at once, then combined level by level.](flows.svg)

Each step is done by the browser, the server or a worker. Between steps, the server puts a task in the queue, and the first suitable worker that asks takes it. When a worker dies mid-task, its lease runs out and another worker takes the task.

- **A document:** the server stores the upload and queues EXTRACT. A worker reads the text, and each scanned page becomes its own OCR task. The server cuts the text into chunks and queues EMBED. A worker turns the chunks into vectors. Then the document can be searched and asked about.
- **A question:** the server queues EMBED for the question, ahead of other work. It then searches only the asker's own documents, by meaning and by keywords. It queues GENERATE with the best passages, numbered. A worker writes the answer, which streams to the browser piece by piece, with each fact citing its passage.
- **A summary:** the server cuts the document into parts of up to 12,000 characters, one SUMMARIZE task each, so several PCs work at once. It groups the part summaries into tasks of the next level, until one task writes the whole summary.

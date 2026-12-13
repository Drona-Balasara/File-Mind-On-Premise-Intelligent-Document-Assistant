import { type DragEvent, useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router'
import { type Doc, deleteDocument, listDocuments, uploadDocument } from '../api'
import { Confirm } from '../ui/Confirm'
import { Button, Island, Sketch } from '../ui/sketch'
import { SummaryPanel } from './Summary'
import './documents.css'

type Upload = { key: string; name: string; progress: number; error?: string }

const ACCEPT = '.pdf,.docx,.txt,.md,.csv,.png,.jpg,.jpeg,.tif,.tiff'
const POLL_MS = 3000

const STATUS_LABEL = { processing: 'Reading', ready: 'Ready', failed: 'Failed' } as const

function size(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 2 ** 20) return `${Math.round(bytes / 1024)} KB`
  return `${(bytes / 2 ** 20).toFixed(1)} MB`
}

export function Documents() {
  const [docs, setDocs] = useState<Doc[] | null>(null)
  const [error, setError] = useState('')
  const [uploads, setUploads] = useState<Upload[]>([])
  const [deleting, setDeleting] = useState<Doc | null>(null) // asking to confirm
  const [summaryOf, setSummaryOf] = useState<string | null>(null) // the document whose summary is open
  const [dragging, setDragging] = useState(false)
  const picker = useRef<HTMLInputElement>(null)

  const load = useCallback(
    () =>
      listDocuments().then(
        (d) => {
          setDocs(d)
          setError('')
        },
        (e: Error) => setError(e.message),
      ),
    [],
  )

  useEffect(() => {
    load()
  }, [load])

  // Documents are read by the workers in the background: refresh until none is still reading.
  const reading = docs?.some((d) => d.status === 'processing')
  useEffect(() => {
    if (!reading) return
    const timer = setInterval(load, POLL_MS)
    return () => clearInterval(timer)
  }, [reading, load])

  const upload = (files: FileList | null) => {
    for (const file of Array.from(files ?? [])) {
      const key = `${file.name}-${crypto.randomUUID()}`
      const patch = (p: Partial<Upload>) =>
        setUploads((all) => all.map((u) => (u.key === key ? { ...u, ...p } : u)))
      setUploads((all) => [...all, { key, name: file.name, progress: 0 }])
      uploadDocument(file, (progress) => patch({ progress }))
        .then(() => {
          setUploads((all) => all.filter((u) => u.key !== key))
          load()
        })
        .catch((e: Error) => patch({ error: e.message }))
    }
  }

  const onDrop = (e: DragEvent) => {
    e.preventDefault()
    setDragging(false)
    upload(e.dataTransfer.files)
  }

  const remove = async (doc: Doc) => {
    setDeleting(null)
    try {
      await deleteDocument(doc.id)
      setDocs((all) => all?.filter((d) => d.id !== doc.id) ?? null)
    } catch (e) {
      setError((e as Error).message)
    }
  }

  return (
    <div className="stack">
      <Island seed="documents-island">
        <h1>Documents</h1>
        <Sketch
          seed="drop-zone"
          roughness={2}
          className={`drop-zone ${dragging ? 'is-dragging' : ''}`}
          onDragOver={(e: DragEvent) => {
            e.preventDefault()
            setDragging(true)
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
        >
          <p className="hand drop-title">Drop files here</p>
          <p className="muted">PDF, Word, text, Markdown, CSV or a scanned image. Up to 50 MB each.</p>
          <Button seed="choose-files" variant="primary" onClick={() => picker.current?.click()}>
            Choose files
          </Button>
          <input
            ref={picker}
            type="file"
            multiple
            accept={ACCEPT}
            hidden
            onChange={(e) => {
              upload(e.target.files)
              e.target.value = ''
            }}
          />
        </Sketch>

        {uploads.length > 0 && (
          <ul className="uploads" aria-label="Uploads">
            {uploads.map((u) => (
              <li key={u.key}>
                <span className="doc-name">{u.name}</span>
                {u.error ? (
                  <>
                    <span role="alert" className="pill pill-failed">
                      {u.error}
                    </span>
                    <Button
                      seed={`dismiss-${u.key}`}
                      variant="quiet"
                      onClick={() => setUploads((all) => all.filter((x) => x.key !== u.key))}
                    >
                      Dismiss
                    </Button>
                  </>
                ) : (
                  <progress max={1} value={u.progress} aria-label={`Uploading ${u.name}`} />
                )}
              </li>
            ))}
          </ul>
        )}
      </Island>

      <Island seed="library-island" aria-labelledby="library-title">
        <h2 id="library-title">Your library</h2>
        {error && (
          <p role="alert" className="error">
            {error}
          </p>
        )}
        {docs === null && !error && <p className="muted">Loading…</p>}
        {docs?.length === 0 && (
          <p className="muted">Nothing here yet. Add a document above, then ask about it.</p>
        )}
        {docs && docs.length > 0 && (
          <ul className="doc-list">
            {docs.map((d) => (
              <li key={d.id}>
                <div className="doc-main">
                  <span className="doc-name">{d.filename}</span>
                  <span className="muted doc-meta">
                    {size(d.size_bytes)}
                    {d.page_count ? `, ${d.page_count} ${d.page_count === 1 ? 'page' : 'pages'}` : ''}
                  </span>
                  {d.status === 'failed' && d.error && <span className="doc-error">{d.error}</span>}
                </div>
                <span className={`pill pill-${d.status}`}>{STATUS_LABEL[d.status]}</span>
                {d.status === 'ready' && (
                  <Button
                    seed={`summary-${d.id}`}
                    variant="quiet"
                    aria-label={`Summary of ${d.filename}`}
                    aria-expanded={summaryOf === d.id}
                    aria-controls={`summary-${d.id}`}
                    onClick={() => setSummaryOf(summaryOf === d.id ? null : d.id)}
                  >
                    Summary
                  </Button>
                )}
                <Link className="doc-board hand" to={`/app/documents/${d.id}/board`} aria-label={`Board for ${d.filename}`}>
                  Board
                </Link>
                <Button
                  seed={`delete-${d.id}`}
                  variant="quiet"
                  aria-label={`Delete ${d.filename}`}
                  onClick={() => setDeleting(d)}
                >
                  Delete
                </Button>
                {summaryOf === d.id && <SummaryPanel id={`summary-${d.id}`} docId={d.id} />}
              </li>
            ))}
          </ul>
        )}
      </Island>
      <Confirm
        open={deleting !== null}
        title={`Delete ${deleting?.filename ?? 'this document'}?`}
        confirmLabel="Delete"
        onConfirm={() => deleting && remove(deleting)}
        onCancel={() => setDeleting(null)}
      >
        This removes the file and its board. New answers no longer use it.
      </Confirm>
    </div>
  )
}

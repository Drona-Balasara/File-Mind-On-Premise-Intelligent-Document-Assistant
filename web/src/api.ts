// The Main Server API. The access token lives in memory only; the httpOnly refresh cookie
// (path /api/auth) renews it, so a page reload signs the user back in without storing tokens.
import { SSEParser } from './sse'

export type Role = 'admin' | 'employee'
export type User = { id: string; email: string; role: Role }
export type DocumentStatus = 'processing' | 'ready' | 'failed'
export type Doc = {
  id: string
  filename: string
  kind: string
  size_bytes: number
  status: DocumentStatus
  error: string | null
  page_count: number | null
  created_at: string
}
export type Source = {
  n: number
  document_id: string
  filename: string
  page_start: number
  page_end: number
  cited: boolean
}
export type Query = {
  id: string
  question: string
  answer: string
  status: 'pending' | 'answering' | 'done' | 'failed' | 'stopped'
  error: string | null
  sources: Source[]
  search_mode: string | null
  model: string | null
  created_at: string
  finished_at: string | null
}

export class ApiError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

let accessToken: string | null = null
let refreshing: Promise<boolean> | null = null
let onSignedOut: () => void = () => {}

export function whenSignedOut(callback: () => void) {
  onSignedOut = callback
}

async function errorFrom(r: Response): Promise<ApiError> {
  let message = `${r.status} ${r.statusText}`
  try {
    const body = await r.json()
    if (typeof body.detail === 'string') message = body.detail
    else if (Array.isArray(body.detail)) message = body.detail.map((d: { msg: string }) => d.msg).join('; ')
  } catch {
    // not JSON: keep the status line
  }
  return new ApiError(r.status, message)
}

const refreshOnce = () => fetch('/api/auth/refresh', { method: 'POST', credentials: 'same-origin' })

/** Get a new access token from the refresh cookie. One refresh at a time: the server rotates
 * the cookie on each use, so parallel refreshes would trip its reuse detection. Another tab may
 * have just rotated it: the server refuses the old cookie for a few seconds without ending the
 * session, so one retry, with the cookie the other tab received, tells the two cases apart. */
export function refresh(): Promise<boolean> {
  refreshing ??= refreshOnce()
    .then(async (r) => {
      if (r.status !== 401) return r
      await new Promise((resolve) => setTimeout(resolve, 500))
      return refreshOnce()
    })
    .then(async (r) => {
      accessToken = r.ok ? (await r.json()).access_token : null
      return r.ok
    })
    .catch(() => false)
    .finally(() => {
      refreshing = null
    })
  return refreshing
}

/** fetch with the access token; on 401 refresh once and retry, else sign out. */
async function authed(path: string, init: RequestInit = {}): Promise<Response> {
  const send = () =>
    fetch(path, {
      ...init,
      credentials: 'same-origin',
      headers: { ...init.headers, ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {}) },
    })
  let r = await send()
  if (r.status === 401 && (await refresh())) r = await send()
  if (r.status === 401) {
    accessToken = null
    onSignedOut()
  }
  return r
}

async function json<T>(path: string, init: RequestInit = {}): Promise<T> {
  const r = await authed(path, init)
  if (!r.ok) throw await errorFrom(r)
  return r.status === 204 ? (undefined as T) : r.json()
}

const jsonBody = (body: unknown): RequestInit => ({
  body: JSON.stringify(body),
  headers: { 'Content-Type': 'application/json' },
})

export async function login(email: string, password: string): Promise<User> {
  const r = await fetch('/api/auth/login', {
    method: 'POST',
    credentials: 'same-origin',
    ...jsonBody({ email, password }),
  })
  if (!r.ok) throw await errorFrom(r)
  accessToken = (await r.json()).access_token
  return me()
}

export async function logout(): Promise<void> {
  await fetch('/api/auth/logout', { method: 'POST', credentials: 'same-origin' }).catch(() => {})
  accessToken = null
}

export const me = () => json<User>('/api/auth/me')
export const listDocuments = () => json<Doc[]>('/api/documents')
export const deleteDocument = (id: string) => json<void>(`/api/documents/${id}`, { method: 'DELETE' })
export const listQueries = () => json<Query[]>('/api/queries')
/** Stop a question being answered: the worker stops writing it too. */
export const stopQuery = (id: string) => json<void>(`/api/queries/${id}/stop`, { method: 'POST' })
export const getDocument = (id: string) => json<Doc>(`/api/documents/${id}`)

/** A document's summary: parts summarized side by side on the workers, then combined. */
export type Summary = {
  status: 'pending' | 'done' | 'failed'
  summary: string | null
  error: string | null
  model: string | null
  parts: number
  parts_done: number
  workers: number
  created_at: string
  finished_at: string | null
}
export const getSummary = (id: string) => json<Summary>(`/api/documents/${id}/summary`)
export const startSummary = (id: string) => json<Summary>(`/api/documents/${id}/summary`, { method: 'POST' })

/** Excalidraw elements; the server stores them as given, for the board's owner only. */
export type Board = { elements: readonly object[]; updated_at: string | null }
export const getBoard = (id: string) => json<Board>(`/api/documents/${id}/board`)
/** base: the version this edit started from; the server refuses it (409) if the board is newer. */
export const saveBoard = (id: string, elements: readonly object[], base: string | null) =>
  json<Board>(`/api/documents/${id}/board`, { method: 'PUT', ...jsonBody({ elements, base }) })

/** Upload with progress: fetch cannot report upload progress, XMLHttpRequest can. */
/** Run at most `size` jobs at once; the others wait their turn, in order. */
export function pool(size: number) {
  let free = size
  const waiting: (() => void)[] = []
  return async <T>(job: () => Promise<T>): Promise<T> => {
    if (free > 0) free--
    else await new Promise<void>((resolve) => waiting.push(resolve))
    try {
      return await job()
    } finally {
      const next = waiting.shift()
      if (next) next() // hand the slot straight on
      else free++
    }
  }
}

// The server holds each upload in memory while it checks and stores it: a dropped folder of
// large scans, sent all at once, could take gigabytes of its RAM.
const uploadTurn = pool(3)

export function uploadDocument(file: File, onProgress: (fraction: number) => void): Promise<Doc> {
  const attempt = () =>
    new Promise<XMLHttpRequest>((resolve, reject) => {
      const xhr = new XMLHttpRequest()
      xhr.open('POST', '/api/documents')
      if (accessToken) xhr.setRequestHeader('Authorization', `Bearer ${accessToken}`)
      xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total)
      xhr.onload = () => resolve(xhr)
      xhr.onerror = () => reject(new ApiError(0, 'The upload failed: check your connection.'))
      const form = new FormData()
      form.append('file', file)
      xhr.send(form)
    })
  return uploadTurn(() => attempt()).then(async (xhr) => {
    if (xhr.status === 401 && (await refresh())) xhr = await uploadTurn(() => attempt())
    if (xhr.status === 401) onSignedOut()
    if (xhr.status >= 200 && xhr.status < 300) return JSON.parse(xhr.responseText)
    let message = `${xhr.status} ${xhr.statusText}`
    try {
      message = JSON.parse(xhr.responseText).detail ?? message
    } catch {
      // keep the status line
    }
    throw new ApiError(xhr.status, message)
  })
}

export type AskEvent =
  | { event: 'query'; data: Query }
  | { event: 'delta'; data: { text: string } }
  | { event: 'reset'; data: { text: string } }
  | { event: 'done'; data: Query }
  | { event: 'stopped'; data: Query }
  | { event: 'error' | 'timeout'; data: { message: string } }

/** Ask a question and receive the answer as it is written. */
export async function ask(
  question: string,
  onEvent: (e: AskEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const r = await authed('/api/queries', { method: 'POST', signal, ...jsonBody({ question }) })
  if (!r.ok || !r.body) throw await errorFrom(r)
  const reader = r.body.pipeThrough(new TextDecoderStream()).getReader()
  const parser = new SSEParser()
  for (;;) {
    const { value, done } = await reader.read()
    if (done) return
    for (const e of parser.push(value)) onEvent({ event: e.event, data: JSON.parse(e.data) } as AskEvent)
  }
}

// --- Admin: the server answers 403 to anyone else -----------------------------------------

export type Capability = 'EXTRACT' | 'OCR' | 'EMBED' | 'GENERATE' | 'SUMMARIZE'
export type WorkerState = 'active' | 'draining' | 'disabled'
export type Gpu = { name: string; vram_total_mb: number; vram_free_mb: number; util_percent: number }
/** Free-form: each worker reports what its OS and drivers can tell. */
export type WorkerMetrics = {
  cpu_percent?: number
  cpu_count?: number
  ram_total_mb?: number
  ram_available_mb?: number
  gpus?: Gpu[]
  os?: string
  worker_version?: string
  models?: string[]
}
export type RunningTask = { id: number; type: Capability; started_at: string | null }
export type Worker = {
  id: string
  name: string
  capabilities: Capability[]
  state: WorkerState
  last_heartbeat: string | null
  metrics: WorkerMetrics
  created_at: string
  online: boolean
  running: RunningTask[]
}
/** The token is shown once: the server keeps only its hash. */
export type WorkerToken = { worker: { id: string; name: string }; token: string }
export type TaskStatus = 'queued' | 'running' | 'done' | 'dead'
export type Task = {
  id: number
  type: Capability
  status: TaskStatus
  priority: number
  error: string | null
  worker_id: string | null
  attempts: number
  max_attempts: number
  created_at: string
  started_at: string | null
  finished_at: string | null
}
export type AuditEntry = {
  id: number
  at: string
  actor_id: string | null
  actor_email: string | null
  action: string
  target: string | null
  ip: string | null
  detail: Record<string, unknown>
}
export type FinishedCount = { done: number; dead: number }
export type Stats = {
  workers_online: number
  workers_total: number
  documents: number
  questions_24h: number
  queue: { type: Capability; queued: number; running: number; dead: number }[]
  /** The last 24 hours, oldest first: the last entry is the last 60 minutes. */
  throughput: FinishedCount[]
  per_worker: (FinishedCount & { name: string })[]
}
export type ModelSetting = { capability: 'EMBED' | 'GENERATE'; tag: string | null; default_tag: string | null }
export type Account = User & { is_active: boolean; created_at: string }
export type AccountChange = { role?: Role; is_active?: boolean; password?: string }

export const admin = {
  stats: () => json<Stats>('/api/admin/stats'),
  workers: () => json<Worker[]>('/api/admin/workers'),
  addWorker: (name: string) => json<WorkerToken>('/api/admin/workers', { method: 'POST', ...jsonBody({ name }) }),
  setWorkerState: (id: string, state: WorkerState) =>
    json<void>(`/api/admin/workers/${id}`, { method: 'PATCH', ...jsonBody({ state }) }),
  newToken: (id: string) => json<WorkerToken>(`/api/admin/workers/${id}/token`, { method: 'POST' }),
  tasks: (status: TaskStatus, limit: number) => json<Task[]>(`/api/admin/tasks?status=${status}&limit=${limit}`),
  retryTask: (id: number) => json<Task>(`/api/admin/tasks/${id}/retry`, { method: 'POST' }),
  users: () => json<Account[]>('/api/admin/users'),
  addUser: (email: string, password: string, role: Role) =>
    json<Account>('/api/admin/users', { method: 'POST', ...jsonBody({ email, password, role }) }),
  updateUser: (id: string, change: AccountChange) =>
    json<Account>(`/api/admin/users/${id}`, { method: 'PATCH', ...jsonBody(change) }),
  models: () => json<ModelSetting[]>('/api/admin/models'),
  setModel: (capability: ModelSetting['capability'], tag: string | null) =>
    json<ModelSetting>(`/api/admin/models/${capability}`, { method: 'PUT', ...jsonBody({ tag }) }),
  audit: (filters: URLSearchParams) => json<AuditEntry[]>(`/api/admin/audit?${filters}`),
}

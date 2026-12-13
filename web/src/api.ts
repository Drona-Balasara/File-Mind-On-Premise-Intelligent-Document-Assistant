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

/** Excalidraw elements; the server stores them as given, for the board's owner only. */
export type Board = { elements: readonly object[]; updated_at: string | null }
export const getBoard = (id: string) => json<Board>(`/api/documents/${id}/board`)
/** base: the version this edit started from; the server refuses it (409) if the board is newer. */
export const saveBoard = (id: string, elements: readonly object[], base: string | null) =>
  json<Board>(`/api/documents/${id}/board`, { method: 'PUT', ...jsonBody({ elements, base }) })

/** Upload with progress: fetch cannot report upload progress, XMLHttpRequest can. */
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
  return attempt().then(async (xhr) => {
    if (xhr.status === 401 && (await refresh())) xhr = await attempt()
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

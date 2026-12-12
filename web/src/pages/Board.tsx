// The Document Board: an Excalidraw whiteboard per document, saved to the server as you draw.
// Loaded on demand: Excalidraw is most of the app's weight and only this page needs it.
import { convertToExcalidrawElements, Excalidraw, MainMenu } from '@excalidraw/excalidraw'
import '@excalidraw/excalidraw/index.css'
import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router'
import { type Board as BoardData, type Doc, getBoard, getDocument, saveBoard } from '../api'
import './board.css'

const SAVE_DELAY_MS = 1000

/** What "Sketch this answer" sends here: the note to drop on the board. */
export type SketchNote = { question: string; answer: string }

type Elements = Parameters<NonNullable<Parameters<typeof Excalidraw>[0]['onChange']>>[0]

const dark = () => matchMedia('(prefers-color-scheme: dark)').matches

/** A sticky note under everything already drawn: the question as its title, then the answer. */
function noteElements(note: SketchNote, below: Elements) {
  const live = below.filter((e) => !e.isDeleted)
  const y = live.length ? Math.max(...live.map((e) => e.y + e.height)) + 60 : 0
  const x = live.length ? Math.min(...live.map((e) => e.x)) : 0
  return convertToExcalidrawElements([
    {
      type: 'rectangle',
      x,
      y,
      width: 520,
      backgroundColor: '#ffec99',
      fillStyle: 'solid',
      roundness: { type: 3 },
      label: { text: `${note.question}\n\n${note.answer}`, textAlign: 'left', verticalAlign: 'top', fontSize: 16 },
    },
  ])
}

export default function Board() {
  const { id = '' } = useParams()
  const location = useLocation()
  const navigate = useNavigate()
  const [doc, setDoc] = useState<Doc | null>(null)
  const [board, setBoard] = useState<BoardData | null>(null)
  const [error, setError] = useState('')
  const [saved, setSaved] = useState<'saved' | 'saving' | 'failed'>('saved')
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined)
  const lastSaved = useRef('')
  // "Sketch this answer" passes a note in the navigation state. Read it once: it is cleared
  // below, so a reload does not add it again.
  const [note] = useState(() => (location.state as { note?: SketchNote } | null)?.note)

  useEffect(() => {
    let stale = false // a newer load took over: do not add or save the note twice
    Promise.all([getDocument(id), getBoard(id)]).then(
      ([d, b]) => {
        if (stale) return
        lastSaved.current = JSON.stringify(b.elements)
        // The note goes into the initial scene: Excalidraw applies initialData after mount,
        // so anything added to the scene before that is lost.
        const elements = note ? [...b.elements, ...noteElements(note, b.elements as Elements)] : b.elements
        if (note) saveBoard(id, elements).catch(() => setSaved('failed'))
        setDoc(d)
        setBoard({ ...b, elements })
      },
      (e: Error) => setError(e.message),
    )
    return () => {
      stale = true
    }
  }, [id, note])

  useEffect(() => {
    if (note) navigate('.', { replace: true, state: null })
  }, [note, navigate])

  // Saves run one at a time and always send the newest scene, so an older save that finishes
  // late can neither overwrite a newer one nor show "Saved" while an edit is still waiting.
  const pending = useRef<string | null>(null) // the newest unsaved scene, as JSON
  const inFlight = useRef(false)
  const flush = useCallback(function flush() {
    clearTimeout(timer.current)
    const json = pending.current
    if (inFlight.current || json === null) return
    pending.current = null
    inFlight.current = true
    saveBoard(id, JSON.parse(json))
      .then(
        () => {
          lastSaved.current = json
        },
        () => {
          pending.current ??= json // retried with the next edit or flush
          setSaved('failed')
        },
      )
      .finally(() => {
        inFlight.current = false
        if (pending.current !== null && pending.current !== json) flush()
        else if (pending.current === null) setSaved('saved')
      })
  }, [id])

  // Leaving the board saves what is waiting; closing the tab with an unsaved edit asks first.
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => {
      if (pending.current !== null || inFlight.current) e.preventDefault()
    }
    window.addEventListener('beforeunload', warn)
    return () => {
      window.removeEventListener('beforeunload', warn)
      flush()
    }
  }, [flush])

  const onChange = (elements: Elements) => {
    const json = JSON.stringify(elements.filter((e) => !e.isDeleted))
    // Selection, scrolling and zoom are not edits.
    if (json === (pending.current ?? lastSaved.current)) return
    pending.current = json
    setSaved('saving')
    clearTimeout(timer.current)
    timer.current = setTimeout(flush, SAVE_DELAY_MS)
  }

  if (error)
    return (
      <p role="alert" className="error">
        {error}
      </p>
    )
  if (!board || !doc) return <p className="muted hand">Opening the board…</p>

  return (
    <div className="board">
      <div className="board-bar row">
        <Link to="/app/documents">Documents</Link>
        <h1 className="board-title">{doc.filename}</h1>
        <span className="muted" role="status">
          {saved === 'saving' ? 'Saving…' : saved === 'failed' ? 'Not saved: check your connection' : 'Saved'}
        </span>
      </div>
      <div className="board-canvas">
        <Excalidraw
          initialData={{ elements: board.elements as Elements, scrollToContent: true }}
          onChange={onChange}
          theme={dark() ? 'dark' : 'light'}
          name={doc.filename}
          UIOptions={{
            canvasActions: { loadScene: false, saveToActiveFile: false, export: false },
            tools: { image: false },
          }}
        >
          <MainMenu>
            <MainMenu.DefaultItems.SaveAsImage />
            <MainMenu.DefaultItems.SearchMenu />
            <MainMenu.DefaultItems.Help />
            <MainMenu.DefaultItems.ClearCanvas />
            <MainMenu.Separator />
            <MainMenu.DefaultItems.ToggleTheme />
            <MainMenu.DefaultItems.ChangeCanvasBackground />
          </MainMenu>
        </Excalidraw>
      </div>
    </div>
  )
}

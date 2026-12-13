// The Document Board: an Excalidraw whiteboard per document, saved to the server as you draw.
// Loaded on demand: Excalidraw is most of the app's weight and only this page needs it.
import { convertToExcalidrawElements, Excalidraw, MainMenu } from '@excalidraw/excalidraw'
import '@excalidraw/excalidraw/index.css'
import { useEffect, useMemo, useState } from 'react'
import { Link, useBlocker, useLocation, useNavigate, useParams } from 'react-router'
import { type Board as BoardData, type Doc, getBoard, getDocument, saveBoard } from '../api'
import { boardSaver, type SaveStatus } from '../boardSaver'
import { Confirm } from '../ui/Confirm'
import { Button } from '../ui/sketch'
import './board.css'

/** What "Sketch this answer" sends here: the note to drop on the board. */
export type SketchNote = { question: string; answer: string }

type Elements = Parameters<NonNullable<Parameters<typeof Excalidraw>[0]['onChange']>>[0]

const dark = () => matchMedia('(prefers-color-scheme: dark)').matches

// The save each board started when it was left. Opening the board again waits for it, or the
// board would load without the last strokes and its next save would look like a conflict.
const leaving = new Map<string, Promise<void>>()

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
  const [saved, setSaved] = useState<SaveStatus>('saved')
  const saver = useMemo(
    () => boardSaver((elements, base) => saveBoard(id, elements, base), () => getBoard(id), setSaved),
    [id],
  )
  // "Sketch this answer" passes a note in the navigation state. Read it once: it is cleared
  // below, so a reload does not add it again.
  const [note] = useState(() => (location.state as { note?: SketchNote } | null)?.note)

  useEffect(() => {
    let stale = false // a newer load took over: do not add or save the note twice
    Promise.all([getDocument(id), (leaving.get(id) ?? Promise.resolve()).then(() => getBoard(id))]).then(
      ([d, b]) => {
        if (stale) return
        saver.loaded(b.elements, b.updated_at)
        // The note goes into the initial scene: Excalidraw applies initialData after mount,
        // so anything added to the scene before that is lost.
        const elements = note ? [...b.elements, ...noteElements(note, b.elements as Elements)] : b.elements
        if (note) saver.now(elements)
        setDoc(d)
        setBoard({ ...b, elements })
      },
      (e: Error) => setError(e.message),
    )
    return () => {
      stale = true
    }
  }, [id, note, saver])

  useEffect(() => {
    if (note) navigate('.', { replace: true, state: null })
  }, [note, navigate])

  // Leaving the board saves what is waiting; closing the tab with an unsaved edit asks first.
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => {
      if (saver.unsaved()) e.preventDefault()
    }
    window.addEventListener('beforeunload', warn)
    return () => {
      window.removeEventListener('beforeunload', warn)
      leaving.set(id, saver.now())
    }
  }, [id, saver])

  // Leaving inside the app cannot save after a conflict or a failed save (beforeunload covers
  // only the tab), so ask.
  const blocker = useBlocker(saved === 'conflict' || saved === 'failed')

  const onChange = (elements: Elements) => saver.change(elements.filter((e) => !e.isDeleted))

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
        <span className={saved === 'conflict' ? 'error' : 'muted'} role="status">
          {saved === 'saving'
            ? 'Saving…'
            : saved === 'failed'
              ? 'Not saved: check your connection'
              : saved === 'conflict'
                ? 'Not saved: this board changed in another tab or on another PC.'
                : 'Saved'}
        </span>
        {saved === 'conflict' && (
          <>
            <Button seed="board-keep" onClick={() => saver.keepMine()}>
              Keep my version
            </Button>
            <Button seed="board-reload" variant="primary" onClick={() => window.location.reload()}>
              Reload the board
            </Button>
          </>
        )}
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
            <MainMenu.DefaultItems.ChangeCanvasBackground />
          </MainMenu>
        </Excalidraw>
      </div>
      <Confirm
        open={blocker.state === 'blocked'}
        title="Leave without saving?"
        confirmLabel="Leave without saving"
        onConfirm={() => blocker.proceed?.()}
        onCancel={() => {
          blocker.reset?.()
          saver.now() // after a failed save: try again (a conflict waits for the asker's choice)
        }}
      >
        {saved === 'conflict'
          ? 'This board changed in another tab or on another PC, so your latest edits are not saved. ' +
            'To save them over it, stay and choose Keep my version.'
          : 'The server could not be reached, so your latest edits are not saved. ' +
            'Cancel to stay and try again.'}
      </Confirm>
    </div>
  )
}

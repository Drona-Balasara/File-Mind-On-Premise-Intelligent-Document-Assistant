import { type ReactNode, useId, useLayoutEffect, useRef } from 'react'
import { Button, Island } from './sketch'

type ConfirmProps = {
  open: boolean
  title: string
  children: ReactNode
  confirmLabel: string
  onConfirm: () => void
  onCancel: () => void
  /** danger: the action destroys something. primary: it only changes or shows something. */
  tone?: 'danger' | 'primary'
  /** null: one button only, for a box that just shows something (a new token). */
  cancelLabel?: string | null
}

/** A hand-drawn "are you sure?" box. The native <dialog> traps focus, closes on Esc and makes the
 *  page behind it inert, so no dialog library is needed. Cancel comes first, so it gets focus. */
export function Confirm({
  open,
  title,
  children,
  confirmLabel,
  onConfirm,
  onCancel,
  tone = 'danger',
  cancelLabel = 'Cancel',
}: ConfirmProps) {
  const dialog = useRef<HTMLDialogElement>(null)
  const titleId = useId() // a page can hold two boxes: each is named by its own title

  // A layout effect: the box closes before the next paint, never showing emptied text.
  useLayoutEffect(() => {
    const d = dialog.current
    if (open && !d?.open) d?.showModal()
    if (!open && d?.open) d.close()
  }, [open])

  return (
    <dialog
      ref={dialog}
      className="confirm"
      aria-labelledby={titleId}
      onCancel={(e) => {
        e.preventDefault() // Esc: let the page decide, so open stays the one truth
        onCancel()
      }}
      onClick={(e) => {
        if (e.target === e.currentTarget) onCancel() // a click on the dimmed page around it
      }}
    >
      <Island seed="confirm-island" className="stack">
        <h2 id={titleId}>{title}</h2>
        <div className="confirm-body">{children}</div>
        <div className="row">
          {cancelLabel !== null && (
            <Button seed="confirm-cancel" onClick={onCancel}>
              {cancelLabel}
            </Button>
          )}
          <Button seed="confirm-ok" variant={tone} onClick={onConfirm}>
            {confirmLabel}
          </Button>
        </div>
      </Island>
    </dialog>
  )
}

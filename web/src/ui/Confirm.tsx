import { type ReactNode, useLayoutEffect, useRef } from 'react'
import { Button, Island } from './sketch'

type ConfirmProps = {
  open: boolean
  title: string
  children: ReactNode
  confirmLabel: string
  onConfirm: () => void
  onCancel: () => void
}

/** A hand-drawn "are you sure?" box. The native <dialog> traps focus, closes on Esc and makes the
 *  page behind it inert, so no dialog library is needed. Cancel comes first, so it gets focus. */
export function Confirm({ open, title, children, confirmLabel, onConfirm, onCancel }: ConfirmProps) {
  const dialog = useRef<HTMLDialogElement>(null)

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
      aria-labelledby="confirm-title"
      onCancel={(e) => {
        e.preventDefault() // Esc: let the page decide, so open stays the one truth
        onCancel()
      }}
      onClick={(e) => {
        if (e.target === e.currentTarget) onCancel() // a click on the dimmed page around it
      }}
    >
      <Island seed="confirm-island" className="stack">
        <h2 id="confirm-title">{title}</h2>
        <p>{children}</p>
        <div className="row">
          <Button seed="confirm-cancel" onClick={onCancel}>
            Cancel
          </Button>
          <Button seed="confirm-ok" variant="danger" onClick={onConfirm}>
            {confirmLabel}
          </Button>
        </div>
      </Island>
    </dialog>
  )
}

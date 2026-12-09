import { X } from 'lucide-react'
import { useEffect, useId, useRef, type ReactNode } from 'react'

/**
 * A centred native <dialog>, mounted only while open: focus trap, Escape
 * and backdrop come from the browser rather than from code to maintain.
 */
export function Modal({
  title,
  onClose,
  children,
}: {
  title: string
  onClose: () => void
  children: ReactNode
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const id = useId()
  useEffect(() => {
    const dialog = ref.current
    // jsdom has no showModal; the attribute is enough to render it there.
    if (dialog && !dialog.open) {
      if (typeof dialog.showModal === 'function') dialog.showModal()
      else dialog.setAttribute('open', '')
    }
  }, [])
  return (
    // The width keeps a margin on a phone: max-w-md alone replaces the
    // browser's own dialog margin and pushed « Fermer » off a 412 px screen.
    <dialog
      ref={ref}
      onClose={onClose}
      aria-labelledby={id}
      className="m-auto w-[calc(100vw-2rem)] max-w-md rounded-xl border border-line bg-panel p-0 text-fg backdrop:bg-black/50"
    >
      <header className="flex items-center justify-between border-b border-line px-4 py-3">
        <h2 id={id} className="font-semibold">
          {title}
        </h2>
        <button
          type="button"
          onClick={onClose}
          aria-label="Fermer"
          className="rounded p-1 text-muted hover:text-fg"
        >
          <X size={18} />
        </button>
      </header>
      <div className="p-4">{children}</div>
    </dialog>
  )
}

import type { ReactNode } from 'react'

/** A row of buttons of which one is pressed: « Vente | Location ». */
export function Segmented({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div
      role="group"
      aria-label={label}
      className="inline-flex rounded-md border border-line p-0.5"
    >
      {children}
    </div>
  )
}

export function SegButton({
  active,
  onClick,
  children,
}: {
  active: boolean
  onClick: () => void
  children: ReactNode
}) {
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onClick}
      className={`inline-flex items-center gap-1 rounded px-2.5 py-1 text-sm ${
        active ? 'bg-panel-hover text-fg' : 'text-muted hover:text-fg'
      }`}
    >
      {children}
    </button>
  )
}

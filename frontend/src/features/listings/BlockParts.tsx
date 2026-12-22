import type { ReactNode } from 'react'

// What the ad's two calculations share: « Budget » and « Prix d'offre conseillé ».

export const INPUT = 'mt-1 w-full rounded-md border border-line bg-bg px-2.5 py-1.5 text-sm'

/** Why a field is refused, named by its `aria-describedby`. */
export function Refusal({ id, children }: { id: string; children: ReactNode }) {
  return (
    <p id={id} className="mt-1 text-xs text-accent-fg">
      {children}
    </p>
  )
}

export function Field({
  label,
  children,
  className,
  error,
}: {
  label: string
  children: ReactNode
  className?: string
  /** Why the field is refused: under it, and outside its label. */
  error?: ReactNode
}) {
  return (
    <div className={className}>
      <label className="block text-sm">
        <span className="text-muted">{label}</span>
        {children}
      </label>
      {error}
    </div>
  )
}

/** What the figures rest on: always on screen, under them. */
export function Notes({ children }: { children: ReactNode }) {
  return (
    <ul
      aria-label="Hypothèses du calcul"
      className="flex list-disc flex-col gap-1 pl-4 text-xs text-muted"
    >
      {children}
    </ul>
  )
}

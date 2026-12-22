import type { ReactNode } from 'react'

// Padded beyond its text, margins giving it back: a finger-sized target, same layout.
export const MORE = '-my-2 shrink-0 py-2 text-sm text-muted hover:text-fg'

/** A full-width band of the home page: its title, a link on the right, its content. */
export function Section({
  id,
  title,
  more,
  children,
}: {
  id: string
  title: string
  more?: ReactNode
  children: ReactNode
}) {
  return (
    <section aria-labelledby={id} className="mt-10 min-w-0">
      <div className="mb-4 flex items-baseline justify-between gap-3">
        <h2 id={id} className="text-xl font-semibold tracking-tight">
          {title}
        </h2>
        {more}
      </div>
      {children}
    </section>
  )
}

/** What a band says when it has nothing to draw. */
export function Notice({ children }: { children: ReactNode }) {
  return (
    <p className="rounded-2xl border border-dashed border-line p-6 text-sm text-muted">
      {children}
    </p>
  )
}

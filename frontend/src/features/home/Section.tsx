import type { ReactNode } from 'react'

/** Every block of the home page: a card whose content fills the height the grid gives it. */
export const BLOCK =
  // Stryker disable next-line StringLiteral: the look only, no behaviour hangs on it
  'flex min-h-0 min-w-0 flex-col rounded-2xl border border-line bg-panel px-5 py-4'

/** On a phone: every ad of a block on one row, swiped with a finger. */
export const SWIPE =
  'flex snap-x gap-4 overflow-x-auto overscroll-x-contain pb-2 *:w-60 *:shrink-0 *:snap-start'

/** A block of ads: its title, what steers it, then the ads in the height left. */
export function Section({
  id,
  title,
  steer,
  children,
}: {
  id: string
  title: string
  steer?: ReactNode
  children: ReactNode
}) {
  return (
    <section aria-labelledby={id} className={BLOCK}>
      <div className="mb-2 flex min-h-9 items-center gap-3">
        <h2 id={id} className="shrink-0 font-semibold tracking-tight">
          {title}
        </h2>
        {steer}
      </div>
      {children}
    </section>
  )
}

/** What a block says when it has nothing to draw, in the middle of the room left. */
export function Notice({ children }: { children: ReactNode }) {
  return (
    <div className="grid flex-1 place-items-center py-8">
      <p className="max-w-sm text-center text-sm text-muted">{children}</p>
    </div>
  )
}

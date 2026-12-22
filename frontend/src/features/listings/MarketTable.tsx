import type { ReactNode } from 'react'

/** A table of the market blocks: figures around an ad, scrollable on a phone. */
export function MarketTable({
  caption,
  head,
  right,
  children,
}: {
  caption: string
  head: string[]
  /** The columns of figures, by index: their heading sits right, as they do. */
  right?: number[]
  children: ReactNode
}) {
  return (
    // Focusable so a keyboard user can scroll a table wider than a phone.
    <div
      tabIndex={0}
      role="region"
      aria-label={caption}
      className="relative overflow-x-auto rounded-xl border border-line"
    >
      {/* Tighter on a phone, and no value broken over two lines: five columns
          then fit a 390 px screen. */}
      <table className="w-full text-sm whitespace-nowrap max-sm:text-xs [&_tbody_tr:hover]:bg-panel-hover [&_td]:px-3 [&_td]:py-2 max-sm:[&_td]:px-2 [&_th]:px-3 [&_th]:py-2 max-sm:[&_th]:px-2 [&_tr]:border-t [&_tr]:border-line">
        <caption className="px-3 pt-3 text-left font-medium">{caption}</caption>
        <thead className="text-left text-xs text-muted">
          <tr>
            {head.map((h, i) => (
              <th
                key={h}
                scope="col"
                className={`font-normal ${right?.includes(i) ? 'text-right' : ''}`}
              >
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  )
}

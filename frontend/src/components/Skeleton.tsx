import type { CSSProperties, ReactNode } from 'react'

/**
 * Loading placeholders. They stand in for content that has not arrived yet —
 * slow network, or none at all: React Query pauses its queries while the
 * browser is offline, and `isPending` stays true until the link returns, so
 * a skeleton keeps the layout instead of a blank page.
 *
 * `Skeleton` is one grey block, sized by the caller (`h-4 w-1/2`…). Wrap a
 * group of them in `SkeletonGroup`, which pulses them together and hides them
 * from assistive technology behind one « Chargement… » label.
 */
export function Skeleton({ className = '', style }: { className?: string; style?: CSSProperties }) {
  return <div aria-hidden className={`rounded bg-panel-hover ${className}`} style={style} />
}

/** Lines of text: the last one shorter, as a paragraph ends. */
export function SkeletonText({
  lines = 3,
  className = '',
}: {
  lines?: number
  className?: string
}) {
  return (
    <div aria-hidden className={`space-y-2 ${className}`}>
      {Array.from({ length: lines }, (_, i) => (
        <Skeleton
          key={i}
          className={`h-3.5 ${i === lines - 1 && lines > 1 ? 'w-2/3' : 'w-full'}`}
        />
      ))}
    </div>
  )
}

/** A pulsing, `aria-busy` region with an accessible name. */
export function SkeletonGroup({
  label = 'Chargement…',
  className = '',
  children,
}: {
  label?: string
  className?: string
  children: ReactNode
}) {
  return (
    <div role="status" aria-busy="true" aria-label={label} className={`animate-pulse ${className}`}>
      {children}
    </div>
  )
}

import { useEffect, useState } from 'react'
import { elapsed } from '../../lib/elapsed'

/** The agent's thinking time, ticking every second from `since` (epoch
 * seconds; when it was first drawn if not given). */
export function Thinking({ since, queued = false }: { since?: number; queued?: boolean }) {
  const [now, setNow] = useState(() => Date.now() / 1000)
  const [drawn] = useState(now)
  const from = since ?? drawn
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now() / 1000), 1000)
    return () => clearInterval(timer)
  }, [])
  return (
    <p role="status" className="flex items-center gap-2 text-sm text-muted">
      <span aria-hidden="true" className="size-2 animate-pulse rounded-full bg-accent" />
      {queued
        ? `En attente depuis ${elapsed(now - from)}…`
        : `L’agent réfléchit depuis ${elapsed(now - from)}…`}
    </p>
  )
}

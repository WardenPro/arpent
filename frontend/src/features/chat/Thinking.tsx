import { WifiOff } from 'lucide-react'
import { useEffect, useState } from 'react'
import { elapsed } from '../../lib/elapsed'

interface Props {
  /** Epoch seconds; when it was first drawn if not given. */
  since?: number
  queued?: boolean
  /** The connection dropped, and the page is getting back to the answer. */
  lost?: boolean
}

/** The agent's thinking time, ticking every second from `since`. */
export function Thinking({ since, queued = false, lost = false }: Props) {
  const [now, setNow] = useState(() => Date.now() / 1000)
  const [drawn] = useState(now)
  const from = since ?? drawn
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now() / 1000), 1000)
    return () => clearInterval(timer)
  }, [])
  if (lost)
    return (
      <p role="status" className="flex items-start gap-2 text-sm text-muted">
        <WifiOff size={14} aria-hidden="true" className="mt-0.5 shrink-0" />
        Connexion perdue, reconnexion en cours. Une réponse commencée continue sans vous.
      </p>
    )
  return (
    <p role="status" className="flex items-center gap-2 text-sm text-muted">
      <span aria-hidden="true" className="size-2 animate-pulse rounded-full bg-accent" />
      {queued
        ? `En attente depuis ${elapsed(now - from)}…`
        : `L’agent réfléchit depuis ${elapsed(now - from)}…`}
    </p>
  )
}

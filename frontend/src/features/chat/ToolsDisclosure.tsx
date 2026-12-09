import { ChevronRight } from 'lucide-react'

interface Tool {
  name: string
  ok?: boolean
  duration_ms?: number
}

/** « 3 appels d'outil › » — unfolds into what the assistant ran and how long it took. */
export function ToolsDisclosure({ tools }: { tools: Tool[] }) {
  if (tools.length === 0) return null
  const label = tools.length === 1 ? '1 appel d’outil' : `${tools.length} appels d’outil`
  return (
    <details className="group text-xs text-muted">
      <summary className="inline-flex cursor-pointer list-none items-center gap-1 hover:text-fg">
        {label}
        <ChevronRight size={12} className="transition-transform group-open:rotate-90" aria-hidden />
      </summary>
      <ul className="mt-1 space-y-0.5 border-l border-line pl-3">
        {tools.map((t, i) => (
          <li key={`${t.name}-${i}`} className="flex gap-2">
            <code className="text-fg/80">{t.name}</code>
            <span>
              {t.ok === undefined ? 'en cours…' : t.ok ? 'ok' : 'échec'}
              {t.duration_ms !== undefined && ` · ${(t.duration_ms / 1000).toFixed(1)} s`}
            </span>
          </li>
        ))}
      </ul>
    </details>
  )
}

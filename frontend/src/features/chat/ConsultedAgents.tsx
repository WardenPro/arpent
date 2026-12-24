import { ChevronRight } from 'lucide-react'
import type { Consulted } from '../../api/client'
import { AgentAvatar } from '../agents/AgentAvatar'
import { toolLabel } from '../agents/tool-labels'

/** A specialist being asked has neither answered nor run a tool yet. */
export type ConsultedAgent = Omit<Consulted, 'ok' | 'tools'> & Partial<Consulted>

interface Tool {
  ok?: boolean
  consulted?: ConsultedAgent[]
}

/**
 * Who the general agent really asked, under its answer: the server says it
 * (`council.py`), not the model's own words. Each row unfolds into the
 * question it was put; a specialist that ran no tool is told as such.
 */
export function ConsultedAgents({ tools, pending }: { tools: Tool[]; pending?: boolean }) {
  const rows = tools.flatMap((t) =>
    (t.consulted ?? []).map((agent) => ({ agent, running: !!pending && t.ok === undefined })),
  )
  if (rows.length === 0) return null
  // Asked again in a second round, an agent has two rows but counts once.
  const count = new Set(rows.map((r) => r.agent.agent)).size
  const s = count > 1 ? 's' : ''
  return (
    // A group, not a region: a conversation has several, and each would be the same landmark.
    <div
      role="group"
      aria-label="Spécialistes consultés"
      className="max-w-xl rounded-xl border border-line bg-panel px-3 py-2"
    >
      <p className="text-xs text-muted">
        {rows.some((r) => r.running)
          ? `Consultation de ${count} spécialiste${s}…`
          : `${count} spécialiste${s} consulté${s}`}
      </p>
      <ul className="mt-1">
        {rows.map(({ agent, running }, i) => (
          <li key={i}>
            <Row agent={agent} running={running} />
          </li>
        ))}
      </ul>
    </div>
  )
}

function Row({ agent, running }: { agent: ConsultedAgent; running: boolean }) {
  const used = (agent.tools ?? []).map(toolLabel).join(' · ')
  return (
    <details className="group">
      <summary className="flex cursor-pointer list-none items-center gap-2 rounded-md py-1.5 text-sm hover:bg-panel-hover">
        <AgentAvatar agent={agent} size="sm" />
        <span className="shrink-0 font-medium">{agent.name}</span>
        <span className="min-w-0 flex-1 truncate text-xs text-muted">
          {running ? 'réfléchit…' : !agent.ok ? 'n’a pas répondu' : used || 'sans outil'}
        </span>
        <ChevronRight
          size={14}
          className="shrink-0 text-muted transition-transform group-open:rotate-90"
          aria-hidden
        />
      </summary>
      <div className="mb-1.5 ml-7 space-y-1 border-l border-line pl-3 text-xs text-muted">
        <p>Question posée : « {agent.question} »</p>
        {used && <p>Outils utilisés : {used}</p>}
      </div>
    </details>
  )
}

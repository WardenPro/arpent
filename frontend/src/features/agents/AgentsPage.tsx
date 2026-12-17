import { MessageSquare, Pencil, Plus, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'
import { useAgents, useCreateAgent, useDeleteAgent, useUpdateAgent } from '../../api/agents'
import type { Agent } from '../../api/client'
import { Modal } from '../../components/Modal'
import { Skeleton } from '../../components/Skeleton'
import { AgentAvatar } from './AgentAvatar'
import { AgentForm } from './AgentForm'
import { draftOf, type AgentDraft } from './draft'
import { SchedulesSection } from './SchedulesSection'

type Editing = { agent?: Agent } | null

function toBody(d: AgentDraft) {
  return {
    name: d.name,
    description: d.description,
    instructions: d.instructions,
    model: d.model || null,
    tools: d.allTools ? null : (d.tools ?? []),
  }
}

function AgentCard({ agent, onEdit }: { agent: Agent; onEdit: () => void }) {
  const remove = useDeleteAgent()
  const tools =
    agent.tools == null
      ? 'tous les outils gratuits'
      : agent.tools.includes('consult_agents')
        ? 'consulte jusqu’à 3 agents spécialisés'
        : `${agent.tools.length} outils`
  return (
    <li className="flex flex-col gap-3 rounded-xl border border-line bg-panel p-4">
      <div className="flex items-start gap-3">
        <AgentAvatar agent={agent} />
        <div className="min-w-0">
          <h3 className="font-semibold">{agent.name}</h3>
          <p className="text-sm text-muted">{agent.description || 'Sans description.'}</p>
          <p className="mt-1 text-xs text-muted">{tools}</p>
        </div>
      </div>
      <div className="mt-auto flex items-center gap-2">
        <Link
          to={`/chat?agent=${agent.id}`}
          aria-label={`Discuter avec ${agent.name}`}
          className="inline-flex items-center gap-1.5 rounded-md bg-accent-strong px-3 py-1.5 text-sm font-medium text-white hover:bg-accent-hover"
        >
          <MessageSquare size={14} aria-hidden="true" /> Discuter
        </Link>
        {!agent.system && (
          <>
            <button
              type="button"
              onClick={onEdit}
              aria-label={`Modifier ${agent.name}`}
              className="rounded-md p-1.5 text-muted hover:bg-panel-hover hover:text-fg"
            >
              <Pencil size={15} />
            </button>
            <button
              type="button"
              onClick={() => {
                if (window.confirm(`Supprimer « ${agent.name} » ? Ses conversations restent.`))
                  remove.mutate(agent.id)
              }}
              aria-label={`Supprimer ${agent.name}`}
              className="rounded-md p-1.5 text-muted hover:bg-panel-hover hover:text-fg"
            >
              <Trash2 size={15} />
            </button>
          </>
        )}
      </div>
    </li>
  )
}

function AgentDialog({ editing, onClose }: { editing: NonNullable<Editing>; onClose: () => void }) {
  const create = useCreateAgent()
  const update = useUpdateAgent()
  const { agent } = editing
  const submit = (d: AgentDraft) => {
    const body = toBody(d)
    if (!agent) return create.mutate(body, { onSuccess: onClose })
    const { tools, ...rest } = body
    update.mutate(
      {
        id: agent.id,
        // `model: ""` = back to the default; « every tool » is a flag in a patch.
        body: { ...rest, model: body.model ?? '', all_tools: !tools, ...(tools ? { tools } : {}) },
      },
      { onSuccess: onClose },
    )
  }
  const failed = create.error ?? update.error
  return (
    <Modal title={agent ? `Modifier ${agent.name}` : 'Nouvel agent'} onClose={onClose}>
      <AgentForm
        initial={draftOf(agent)}
        busy={create.isPending || update.isPending}
        error={failed ? failed.message : undefined}
        onSubmit={submit}
      />
    </Modal>
  )
}

/** An agent card on its way: the avatar and its lines, then the button row. */
function AgentCardSkeleton() {
  return (
    <li
      aria-hidden
      className="flex animate-pulse flex-col gap-3 rounded-xl border border-line bg-panel p-4"
    >
      <div className="flex items-start gap-3">
        <span className="size-9 shrink-0 rounded-full bg-panel-hover" />
        <div className="min-w-0 flex-1 space-y-2">
          <Skeleton className="h-4 w-2/5" />
          <Skeleton className="h-3.5 w-4/5" />
          <Skeleton className="h-3 w-1/3" />
        </div>
      </div>
      <Skeleton className="mt-auto h-7 w-24" />
    </li>
  )
}

/** « Agents » : the provided agents, yours, and a way to make one. */
export function AgentsPage() {
  const agents = useAgents()
  const [editing, setEditing] = useState<Editing>(null)
  const provided = agents.data?.filter((a) => a.system) ?? []
  const mine = agents.data?.filter((a) => !a.system) ?? []
  return (
    <div className="workspace-page agents-page">
      {/* A phone stacks the text over the button: side by side, the text
          shrank to a column of two words a line. */}
      <div className="flex flex-col items-start gap-3 sm:flex-row sm:items-center sm:justify-between sm:gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Agents</h1>
          <p className="mt-1 text-sm text-muted">
            Un assistant spécialisé : son rôle, ses outils, son modèle. Aucun ne peut lancer de
            recherche payante.
          </p>
        </div>
        <button
          type="button"
          onClick={() => setEditing({})}
          className="inline-flex shrink-0 items-center gap-1.5 rounded-md border border-line px-3 py-1.5 text-sm hover:bg-panel-hover"
        >
          <Plus size={15} aria-hidden="true" /> Nouvel agent
        </button>
      </div>
      {agents.isError && (
        <p role="alert" className="mt-6 text-sm">
          Les agents ne se chargent pas.
        </p>
      )}
      <section aria-labelledby="mine" className="mt-8">
        <h2 id="mine" className="text-sm font-semibold text-muted">
          Vos agents
        </h2>
        {mine.length === 0 && !agents.isPending ? (
          <p className="mt-2 text-sm text-muted">Vous n’avez pas encore créé d’agent.</p>
        ) : (
          <ul
            className="mt-3 grid gap-3 @2xl/workspace:grid-cols-2 @5xl/workspace:grid-cols-1"
            aria-busy={agents.isPending}
          >
            {agents.isPending
              ? Array.from({ length: 3 }, (_, i) => <AgentCardSkeleton key={i} />)
              : mine.map((a) => (
                  <AgentCard key={a.id} agent={a} onEdit={() => setEditing({ agent: a })} />
                ))}
          </ul>
        )}
      </section>
      <section aria-labelledby="provided" className="mt-8">
        <h2 id="provided" className="text-sm font-semibold text-muted">
          Fournis avec le site
        </h2>
        <ul className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-3" aria-busy={agents.isPending}>
          {agents.isPending
            ? Array.from({ length: 6 }, (_, i) => <AgentCardSkeleton key={i} />)
            : provided.map((a) => <AgentCard key={a.id} agent={a} onEdit={() => undefined} />)}
        </ul>
      </section>
      <SchedulesSection agents={agents.data ?? []} />
      {editing && <AgentDialog editing={editing} onClose={() => setEditing(null)} />}
    </div>
  )
}

import { ArrowLeft, Clock, MessageSquare, Pencil, Plus, Send, Trash2 } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { Link, useSearchParams } from 'react-router'
import {
  useAgentTools,
  useAgents,
  useCreateAgent,
  useDeleteAgent,
  useUpdateAgent,
} from '../../api/agents'
import { useModels } from '../../api/chats'
import type { Agent } from '../../api/client'
import { useLocked } from '../../api/plan'
import { Modal } from '../../components/Modal'
import { LockedAction } from '../../components/Paywall'
import { Skeleton } from '../../components/Skeleton'
import { useAskInNewChat } from '../chat/useAskInNewChat'
import { AgentAvatar } from './AgentAvatar'
import { AgentForm } from './AgentForm'
import { draftOf, type AgentDraft } from './draft'
import { ScheduleDialog, SchedulesSection } from './SchedulesSection'
import { shownTools, toolLabel } from './tool-labels'

type Editing = { agent?: Agent } | null

const quiet =
  // Stryker disable next-line StringLiteral: the buttons' look only, no behaviour hangs on it
  'inline-flex items-center gap-1.5 rounded-md border border-line px-3 py-1.5 text-sm hover:bg-panel-hover'

// Stryker disable next-line ObjectLiteral,BooleanLiteral: history and scroll only — the address and the agent shown are the same
const IN_PLACE = { replace: true, preventScrollReset: true }

// Stryker disable next-line StringLiteral: another word in place of '' adds a class no rule styles
const NO_CLASS = ''

function toBody(d: AgentDraft) {
  return {
    name: d.name,
    description: d.description,
    instructions: d.instructions,
    model: d.model || null,
    tools: d.allTools ? null : (d.tools ?? []),
  }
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

/** One agent in the list on the left: picking it shows it on the right. */
function AgentRow({
  agent,
  selected,
  onPick,
}: {
  agent: Agent
  selected: boolean
  onPick: () => void
}) {
  return (
    <li>
      <button
        type="button"
        onClick={onPick}
        aria-current={selected ? 'true' : undefined}
        className="flex w-full items-center gap-3 px-3 py-2.5 text-left hover:bg-panel-hover aria-[current=true]:bg-panel-hover aria-[current=true]:shadow-[inset_2px_0_0_var(--color-accent)]"
      >
        <AgentAvatar agent={agent} size="list" />
        <span className="min-w-0 truncate text-sm font-medium">{agent.name}</span>
      </button>
    </li>
  )
}

function RowSkeleton() {
  return (
    <li aria-hidden className="flex animate-pulse items-center gap-3 px-3 py-2.5">
      <span className="size-7 shrink-0 rounded-full bg-panel-hover" />
      <Skeleton className="h-3.5 w-3/5" />
    </li>
  )
}

function Group({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <section aria-labelledby={id}>
      <h2 id={id} className="px-3 pt-3 pb-1 text-xs font-semibold text-muted">
        {title}
      </h2>
      {children}
    </section>
  )
}

function Chip({ children, title }: { children: ReactNode; title?: string }) {
  return (
    <li title={title} className="rounded-full border border-line px-2.5 py-0.5 text-xs text-muted">
      {children}
    </li>
  )
}

function Heading({ children }: { children: ReactNode }) {
  return <h3 className="mt-5 mb-2 text-xs font-semibold text-muted">{children}</h3>
}

/** What the agent consults: the specialists for the general agent, else its tools. */
function Consults({ agent, all }: { agent: Agent; all: Agent[] }) {
  // Stryker disable next-line ArrayDeclaration: the catalogue only titles the chips; a stand-in entry names no tool
  const catalogue = useAgentTools().data ?? []
  if (agent.consults) {
    const specialists = all.filter((a) => a.system && !a.consults)
    return (
      <>
        <p className="text-sm text-muted">
          Il pose votre question aux spécialistes utiles, trois au plus, puis résume leurs avis.
        </p>
        <ul aria-label="Spécialistes consultés" className="mt-2 flex flex-wrap gap-1.5">
          {specialists.map((a) => (
            <Chip key={a.id}>{a.name}</Chip>
          ))}
        </ul>
      </>
    )
  }
  if (agent.tools == null)
    return <p className="text-sm text-muted">Tous les outils auxquels vous avez droit.</p>
  const tools = shownTools(agent.tools)
  if (tools.length === 0) return <p className="text-sm text-muted">Aucun outil : il répond seul.</p>
  const about = new Map(catalogue.map((t) => [t.name, t.description]))
  return (
    <ul aria-label="Sources consultées" className="flex flex-wrap gap-1.5">
      {tools.map((name) => (
        <Chip key={name} title={about.get(name)}>
          {toolLabel(name)}
        </Chip>
      ))}
    </ul>
  )
}

/** A question to try: one click opens a conversation with the agent and sends it. */
function Examples({ agent }: { agent: Agent }) {
  const { ask, isPending, isError } = useAskInNewChat()
  const examples = agent.examples
  if (examples.length === 0) return null
  return (
    <>
      <Heading>Essayer</Heading>
      <ul className="grid gap-1.5">
        {examples.map((q) => (
          <li key={q}>
            <button
              type="button"
              onClick={() => ask(q, agent.id)}
              disabled={isPending}
              aria-label={`Demander : ${q}`}
              className="group flex w-full items-center gap-2 rounded-lg border border-line bg-bg px-3 py-2 text-left text-sm hover:bg-panel-hover disabled:opacity-60"
            >
              <span className="min-w-0 flex-1">{q}</span>
              <Send
                size={14}
                aria-hidden="true"
                className="shrink-0 text-muted group-hover:text-fg"
              />
            </button>
          </li>
        ))}
      </ul>
      {isError && (
        <p role="alert" className="mt-2 text-sm">
          La conversation ne s’ouvre pas. Réessayez.
        </p>
      )}
    </>
  )
}

function AgentDetail({
  agent,
  all,
  onBack,
  onEdit,
  onDeleted,
  onSchedule,
}: {
  agent: Agent
  all: Agent[]
  onBack: () => void
  onEdit: () => void
  onDeleted: () => void
  onSchedule: () => void
}) {
  const remove = useDeleteAgent()
  const locked = useLocked()
  // Stryker disable next-line ArrayDeclaration: a stand-in entry has no id, so it never matches the agent's model
  const models = useModels().data?.models ?? []
  const model = agent.model
    ? (models.find((m) => m.id === agent.model)?.label ?? agent.model)
    : 'celui du site, par défaut'
  return (
    <article
      aria-labelledby="agent-name"
      className="mosaic-warm rounded-xl border border-line p-5 md:p-7"
    >
      <button
        type="button"
        onClick={onBack}
        className="mb-4 inline-flex items-center gap-1.5 text-sm text-muted hover:text-fg lg:hidden"
      >
        <ArrowLeft size={15} aria-hidden="true" /> Tous les agents
      </button>
      <div className="flex items-start gap-3">
        <AgentAvatar agent={agent} size="lg" />
        <div className="min-w-0">
          <h2 id="agent-name" className="mb-1 text-2xl font-semibold tracking-tight">
            {agent.name}
          </h2>
          <p className="text-sm text-muted">{agent.description || 'Sans description.'}</p>
        </div>
      </div>
      <Heading>{agent.consults ? 'Qui il consulte' : 'Ce qu’il consulte'}</Heading>
      <Consults agent={agent} all={all} />
      {!agent.system && agent.instructions.trim() && (
        <>
          <Heading>Ses consignes</Heading>
          <p className="line-clamp-4 text-sm whitespace-pre-line text-muted">
            {agent.instructions}
          </p>
        </>
      )}
      <Examples agent={agent} />
      <p className="mt-5 text-xs text-muted">Modèle : {model}</p>
      <div className="mt-4 flex flex-wrap items-center gap-2">
        <Link
          to={`/chat?agent=${agent.id}`}
          aria-label={`Discuter avec ${agent.name}`}
          className="inline-flex items-center gap-1.5 rounded-md bg-accent-strong px-3 py-1.5 text-sm font-medium text-white hover:bg-accent-hover"
        >
          <MessageSquare size={14} aria-hidden="true" /> Discuter
        </Link>
        {locked ? (
          <LockedAction className={quiet}>Planifier</LockedAction>
        ) : (
          <button type="button" onClick={onSchedule} className={quiet}>
            <Clock size={14} aria-hidden="true" /> Planifier
          </button>
        )}
        {!agent.system && (
          <>
            <button
              type="button"
              onClick={onEdit}
              aria-label={`Modifier ${agent.name}`}
              className={quiet}
            >
              <Pencil size={14} aria-hidden="true" /> Modifier
            </button>
            <button
              type="button"
              onClick={() => {
                if (window.confirm(`Supprimer « ${agent.name} » ? Ses conversations restent.`))
                  remove.mutate(agent.id, { onSuccess: onDeleted })
              }}
              aria-label={`Supprimer ${agent.name}`}
              className={quiet}
            >
              <Trash2 size={14} aria-hidden="true" /> Supprimer
            </button>
          </>
        )}
      </div>
    </article>
  )
}

function DetailSkeleton() {
  return (
    <div aria-hidden className="animate-pulse rounded-xl border border-line bg-panel p-5">
      <div className="flex items-start gap-3">
        <span className="size-11 shrink-0 rounded-full bg-panel-hover" />
        <div className="min-w-0 flex-1 space-y-2">
          <Skeleton className="h-5 w-2/5" />
          <Skeleton className="h-3.5 w-4/5" />
        </div>
      </div>
      <Skeleton className="mt-6 h-3 w-1/4" />
      <Skeleton className="mt-3 h-6 w-3/4" />
      <Skeleton className="mt-6 h-8 w-28" />
    </div>
  )
}

/** « Agents » : the list on the left, the one picked on the right, then the schedules.
 *  `?agent=<id>` names the one shown; a phone shows either the list or one agent. */
export function AgentsPage() {
  const agents = useAgents()
  const [params, setParams] = useSearchParams()
  const [editing, setEditing] = useState<Editing>(null)
  const [scheduling, setScheduling] = useState<string | null>(null)
  const all = agents.data ?? []
  const provided = all.filter((a) => a.system)
  const mine = all.filter((a) => !a.system)
  const asked = params.get('agent')
  const selected = all.find((a) => a.id === asked) ?? all[0]
  const pick = (id: string | null) => setParams(id ? { agent: id } : {}, IN_PLACE)
  const rows = (list: Agent[]) =>
    list.map((a) => (
      // Stryker disable next-line OptionalChaining: rows exist only when agents do, so one is selected
      <AgentRow key={a.id} agent={a} selected={a.id === selected?.id} onPick={() => pick(a.id)} />
    ))
  return (
    <div className="workspace-page agents-page">
      {/* A phone stacks the text over the button: side by side, the text
          shrank to a column of two words a line. */}
      <div className="flex flex-col items-start gap-3 sm:flex-row sm:items-center sm:justify-between sm:gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Agents</h1>
          <p className="mt-1 text-sm text-muted">
            Un assistant spécialisé : son rôle, ses outils, son modèle. Seul un compte
            administrateur peut lui faire lancer une recherche payante.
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
      <div className="mt-6 grid items-start gap-6 lg:grid-cols-[18rem_minmax(0,1fr)]">
        <nav
          aria-label="Liste des agents"
          className={`overflow-hidden rounded-xl border border-line bg-panel pb-2 ${asked ? 'hidden lg:block' : NO_CLASS}`}
        >
          <Group id="provided" title="Fournis avec le site">
            <ul aria-busy={agents.isPending}>
              {agents.isPending
                ? Array.from({ length: 6 }, (_, i) => <RowSkeleton key={i} />)
                : rows(provided)}
            </ul>
          </Group>
          <Group id="mine" title="Vos agents">
            {agents.isPending ? (
              <ul aria-busy>
                <RowSkeleton />
              </ul>
            ) : mine.length > 0 ? (
              <ul>{rows(mine)}</ul>
            ) : (
              <button
                type="button"
                onClick={() => setEditing({})}
                className="mx-3 mt-1 flex w-[calc(100%-1.5rem)] items-center gap-2 rounded-lg border border-dashed border-line px-3 py-2 text-left text-sm text-muted hover:bg-panel-hover hover:text-fg"
              >
                <Plus size={14} aria-hidden="true" /> Créer un agent avec vos consignes
              </button>
            )}
          </Group>
        </nav>
        <div className={asked ? NO_CLASS : 'hidden lg:block'}>
          {agents.isPending ? (
            <DetailSkeleton />
          ) : (
            selected && (
              <AgentDetail
                key={selected.id}
                agent={selected}
                all={all}
                onBack={() => pick(null)}
                onEdit={() => setEditing({ agent: selected })}
                onDeleted={() => pick(null)}
                onSchedule={() => setScheduling(selected.id)}
              />
            )
          )}
        </div>
      </div>
      <SchedulesSection agents={all} />
      {editing && <AgentDialog editing={editing} onClose={() => setEditing(null)} />}
      {scheduling && (
        <ScheduleDialog agents={all} agentId={scheduling} onClose={() => setScheduling(null)} />
      )}
    </div>
  )
}

import { ChevronDown, ChevronUp, Plus } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'
import {
  useCreateSchedule,
  useDeleteSchedule,
  useScheduleRuns,
  useSchedules,
  useUpdateSchedule,
} from '../../api/schedules'
import type { Agent, Schedule, ScheduleInput } from '../../api/client'
import { useLocked } from '../../api/plan'
import { Modal } from '../../components/Modal'
import { Paywall } from '../../components/Paywall'
import { Skeleton, SkeletonGroup, SkeletonText } from '../../components/Skeleton'
import { ScheduleForm, type ScheduleDraft } from './ScheduleForm'
import { RUN_STATUS, costOf, rhythmOf, whenOf } from './schedule-format'

const button =
  'inline-flex items-center gap-1.5 rounded-md border border-line px-2.5 py-1 text-sm hover:bg-panel-hover'

function toBody(d: ScheduleDraft): ScheduleInput {
  return { agent_id: d.agentId, question: d.question, days: d.days, time: d.time, tz: d.tz }
}

/** The answers one schedule made, newest occurrence first. */
function Answers({ schedule }: { schedule: Schedule }) {
  const answers = useScheduleRuns(schedule.id)
  if (answers.isError)
    return (
      <p role="alert" className="text-sm">
        Les réponses ne se chargent pas.
      </p>
    )
  if (!answers.data)
    return (
      <SkeletonGroup label="Chargement des réponses…" className="border-t border-line pt-2">
        <SkeletonText lines={2} />
      </SkeletonGroup>
    )
  if (answers.data.length === 0) return <p className="text-sm text-muted">Pas encore de réponse.</p>
  return (
    <ul
      aria-label={`Réponses : ${schedule.agent_name}`}
      className="grid gap-1.5 border-t border-line pt-2 text-sm"
    >
      {answers.data.map((r) => {
        const when = r.scheduled_for ? whenOf(r.scheduled_for, schedule.tz) : ''
        return (
          <li key={r.id} className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span>{when}</span>
            <span className="text-muted">{RUN_STATUS[r.status] ?? r.status}</span>
            <span className="text-muted">{costOf(r)}</span>
            {r.error && <span className="text-muted">({r.error})</span>}
            {r.chat_id && (
              <Link
                to={`/chat/${r.chat_id}`}
                aria-label={`Ouvrir la réponse du ${when}`}
                className="text-accent-strong underline"
              >
                Ouvrir
              </Link>
            )}
          </li>
        )
      })}
    </ul>
  )
}

function ScheduleCard({ schedule: s }: { schedule: Schedule }) {
  const update = useUpdateSchedule()
  const remove = useDeleteSchedule()
  const [open, setOpen] = useState(false)
  const locked = useLocked()
  const last = s.last_run
  return (
    <li className="flex flex-col gap-2 rounded-xl border border-line bg-panel p-4">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="font-semibold">{s.agent_name}</h3>
          <p className="line-clamp-2 text-sm text-muted">{s.question}</p>
        </div>
        <span
          className={`shrink-0 rounded-full px-2 py-0.5 text-xs ${s.active ? 'bg-panel-hover' : 'bg-bg text-muted'}`}
        >
          {s.active ? 'Active' : 'En pause'}
        </span>
      </div>
      <p className="text-sm">{rhythmOf(s)}</p>
      <p className="text-sm text-muted">
        {s.active && s.next_run_at
          ? `Prochain passage : ${whenOf(s.next_run_at, s.tz)}`
          : 'Aucun passage prévu.'}
      </p>
      {s.skipped && <p className="text-sm">Dernier passage sauté : {s.skipped}.</p>}
      {last && (
        <p className="text-sm text-muted">
          Dernière réponse : {RUN_STATUS[last.status] ?? last.status}, coût {costOf(last)}
        </p>
      )}
      <div className="mt-auto flex flex-wrap items-center gap-2 pt-1">
        {(s.active || !locked) && (
          <button
            type="button"
            onClick={() => update.mutate({ id: s.id, active: !s.active })}
            disabled={update.isPending}
            className={button}
          >
            {s.active ? 'Mettre en pause' : 'Reprendre'}
          </button>
        )}
        <button
          type="button"
          onClick={() => setOpen(!open)}
          aria-expanded={open}
          className={button}
        >
          {open ? (
            <ChevronUp size={14} aria-hidden="true" />
          ) : (
            <ChevronDown size={14} aria-hidden="true" />
          )}
          {open ? 'Masquer les réponses' : 'Voir les réponses'}
        </button>
        <button
          type="button"
          onClick={() => {
            if (window.confirm('Supprimer cette planification ? Ses réponses restent.'))
              remove.mutate(s.id)
          }}
          className={button}
        >
          Supprimer
        </button>
      </div>
      {open && <Answers schedule={s} />}
    </li>
  )
}

/** A schedule card on its way: the agent, the question, the rhythm and the next pass, then the buttons. */
function ScheduleCardSkeleton() {
  return (
    <li
      aria-hidden
      className="flex animate-pulse flex-col gap-2 rounded-xl border border-line bg-panel p-4"
    >
      <Skeleton className="h-4 w-2/5" />
      <Skeleton className="h-3.5 w-4/5" />
      <Skeleton className="mt-1 h-3.5 w-1/2" />
      <Skeleton className="h-3.5 w-2/3" />
      <div className="mt-auto flex flex-wrap gap-2 pt-1">
        <Skeleton className="h-7 w-28" />
        <Skeleton className="h-7 w-36" />
      </div>
    </li>
  )
}

/** A new schedule, for the agent given or one picked in the form. */
export function ScheduleDialog({
  agents,
  agentId,
  onClose,
}: {
  agents: Agent[]
  agentId?: string
  onClose: () => void
}) {
  const create = useCreateSchedule()
  return (
    <Modal title="Nouvelle planification" onClose={onClose}>
      <ScheduleForm
        agents={agents}
        agentId={agentId}
        busy={create.isPending}
        error={create.error ? create.error.message : undefined}
        onSubmit={(d) => create.mutate(toBody(d), { onSuccess: onClose })}
      />
    </Modal>
  )
}

/** « Planifications » : a question an agent answers at a fixed rhythm, on the agents page. */
export function SchedulesSection({ agents }: { agents: Agent[] }) {
  const schedules = useSchedules()
  const [creating, setCreating] = useState(false)
  const locked = useLocked()
  const list = schedules.data ?? []
  return (
    <section aria-labelledby="schedules" className="mt-8">
      <div className="flex flex-col items-start gap-3 sm:flex-row sm:items-center sm:justify-between sm:gap-4">
        <div>
          <h2 id="schedules" className="text-sm font-semibold text-muted">
            Planifications
          </h2>
          <p className="mt-1 text-sm text-muted">
            Une question posée à heure fixe, qu’un agent répond dans une nouvelle conversation.
          </p>
        </div>
        {!locked && (
          <button
            type="button"
            onClick={() => setCreating(true)}
            disabled={agents.length === 0}
            className="inline-flex shrink-0 items-center gap-1.5 rounded-md border border-line px-3 py-1.5 text-sm hover:bg-panel-hover disabled:opacity-50"
          >
            <Plus size={15} aria-hidden="true" /> Nouvelle planification
          </button>
        )}
      </div>
      {locked && (
        <div className="mt-3">
          <Paywall title="Planifier une question">
            Chaque lundi à 8 h, un agent refait le point sur votre recherche et vous montre ce qui
            est nouveau. Réservé aux abonnés.
          </Paywall>
        </div>
      )}
      {schedules.isError && (
        <p role="alert" className="mt-3 text-sm">
          Les planifications ne se chargent pas.
        </p>
      )}
      {schedules.isSuccess && list.length === 0 && !locked && (
        <p className="mt-3 text-sm text-muted">Aucune planification.</p>
      )}
      <ul className="mt-3 grid gap-3 lg:grid-cols-2" aria-busy={schedules.isPending}>
        {schedules.isPending
          ? Array.from({ length: 2 }, (_, i) => <ScheduleCardSkeleton key={i} />)
          : list.map((s) => <ScheduleCard key={s.id} schedule={s} />)}
      </ul>
      {creating && <ScheduleDialog agents={agents} onClose={() => setCreating(false)} />}
    </section>
  )
}

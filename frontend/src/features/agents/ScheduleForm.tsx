import { useState, type FormEvent } from 'react'
import type { Agent } from '../../api/client'
import { Select } from '../../components/Select'
import { WEEKDAYS, ZONES } from './schedule-format'

const field =
  'w-full rounded-md border border-line bg-bg px-3 py-2 text-sm outline-none focus:border-accent'

export interface ScheduleDraft {
  agentId: string
  question: string
  days: number[]
  time: string
  tz: string
}

/** Agent, question, weekdays and time of a schedule. */
export function ScheduleForm(props: {
  agents: Agent[]
  /** The agent chosen on opening; the first one otherwise. */
  agentId?: string
  busy: boolean
  error?: string
  onSubmit: (draft: ScheduleDraft) => void
}) {
  const [draft, setDraft] = useState<ScheduleDraft>({
    // Stryker disable next-line OptionalChaining,StringLiteral: the form only opens with at least one agent
    agentId: props.agentId ?? props.agents[0]?.id ?? '',
    question: '',
    days: [1],
    time: '08:00',
    tz: 'Europe/Paris',
  })
  const set = (patch: Partial<ScheduleDraft>) => setDraft((d) => ({ ...d, ...patch }))
  const toggleDay = (iso: number) =>
    set({
      days: draft.days.includes(iso)
        ? draft.days.filter((d) => d !== iso)
        : [...draft.days, iso].sort((a, b) => a - b),
    })
  const submit = (e: FormEvent) => {
    e.preventDefault()
    props.onSubmit(draft)
  }
  const incomplete = !draft.agentId || !draft.question.trim() || draft.days.length === 0
  return (
    <form onSubmit={submit} className="grid gap-3 p-4">
      <label className="grid gap-1 text-sm">
        Agent
        <Select
          required
          value={draft.agentId}
          onChange={(e) => set({ agentId: e.target.value })}
          className={field}
        >
          {props.agents.map((a) => (
            <option key={a.id} value={a.id}>
              {a.name}
            </option>
          ))}
        </Select>
      </label>
      <label className="grid gap-1 text-sm">
        Question
        <textarea
          required
          rows={3}
          maxLength={4000}
          value={draft.question}
          onChange={(e) => set({ question: e.target.value })}
          placeholder="Refais le point sur les annonces de Nancy."
          className={field}
        />
      </label>
      <fieldset className="grid gap-1 text-sm">
        <legend className="mb-1">Jours</legend>
        <div className="flex flex-wrap gap-x-4 gap-y-1">
          {WEEKDAYS.map((w) => (
            <label key={w.iso} className="flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={draft.days.includes(w.iso)}
                onChange={() => toggleDay(w.iso)}
              />
              {w.label}
            </label>
          ))}
        </div>
      </fieldset>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="grid gap-1 text-sm">
          Heure
          <input
            type="time"
            required
            step={60}
            value={draft.time}
            onChange={(e) => set({ time: e.target.value })}
            className={field}
          />
        </label>
        <label className="grid gap-1 text-sm">
          Fuseau horaire
          <Select value={draft.tz} onChange={(e) => set({ tz: e.target.value })} className={field}>
            {ZONES.map((z) => (
              <option key={z} value={z}>
                {z}
              </option>
            ))}
          </Select>
        </label>
      </div>
      <p className="text-xs text-muted">
        Au plus un passage par jour. Un passage que le quota du mois ou la file d’attente refuserait
        à une question posée à la main est sauté, et la planification dit pourquoi.
      </p>
      {props.error && (
        <p role="alert" className="text-sm">
          {props.error}
        </p>
      )}
      <div className="flex justify-end">
        <button
          type="submit"
          disabled={props.busy || incomplete}
          className="rounded-md bg-accent-strong px-3 py-1.5 text-sm font-medium text-white hover:bg-accent-hover disabled:opacity-50"
        >
          Planifier
        </button>
      </div>
    </form>
  )
}

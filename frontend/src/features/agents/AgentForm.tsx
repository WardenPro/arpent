import { useState, type FormEvent } from 'react'
import { useAgentTools } from '../../api/agents'
import { useModels } from '../../api/chats'
import { Select } from '../../components/Select'
import type { AgentDraft } from './draft'

const field =
  'w-full rounded-md border border-line bg-bg px-3 py-2 text-sm outline-none focus:border-accent'

/** Name, role, tools and model of a personal agent. */
export function AgentForm(props: {
  initial: AgentDraft
  busy: boolean
  error?: string
  onSubmit: (draft: AgentDraft) => void
}) {
  const [draft, setDraft] = useState(props.initial)
  const tools = useAgentTools().data ?? []
  const models = useModels().data?.models ?? []
  const set = (patch: Partial<AgentDraft>) => setDraft({ ...draft, ...patch })
  const toggle = (name: string) => {
    const chosen = new Set(draft.tools ?? [])
    if (chosen.has(name)) chosen.delete(name)
    else chosen.add(name)
    set({ tools: [...chosen].sort() })
  }
  const submit = (e: FormEvent) => {
    e.preventDefault()
    props.onSubmit(draft)
  }
  return (
    <form onSubmit={submit} className="grid gap-3 p-4">
      <label className="grid gap-1 text-sm">
        Nom
        <input
          required
          maxLength={80}
          value={draft.name}
          onChange={(e) => set({ name: e.target.value })}
          className={field}
        />
      </label>
      <label className="grid gap-1 text-sm">
        Description
        <input
          maxLength={300}
          value={draft.description ?? ''}
          onChange={(e) => set({ description: e.target.value })}
          className={field}
        />
      </label>
      <label className="grid gap-1 text-sm">
        Instructions
        <textarea
          rows={5}
          maxLength={8000}
          value={draft.instructions ?? ''}
          onChange={(e) => set({ instructions: e.target.value })}
          placeholder="Ce que l'agent doit faire, et comment."
          className={field}
        />
      </label>
      <fieldset className="grid gap-1 text-sm">
        <legend className="mb-1">Outils</legend>
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={draft.allTools}
            onChange={(e) => set({ allTools: e.target.checked })}
          />
          Tous les outils auxquels vous avez droit
        </label>
        {!draft.allTools && (
          <div className="grid max-h-40 grid-cols-1 gap-x-3 sm:grid-cols-2 gap-y-1 overflow-y-auto rounded-md border border-line p-2">
            {tools.map((t) => (
              <label
                key={t.name}
                title={t.description}
                className="flex min-w-0 items-center gap-2 py-1 text-xs sm:py-0"
              >
                <input
                  type="checkbox"
                  checked={draft.tools?.includes(t.name) ?? false}
                  onChange={() => toggle(t.name)}
                />
                <span className="min-w-0 truncate">{t.name}</span>
              </label>
            ))}
          </div>
        )}
      </fieldset>
      <label className="grid gap-1 text-sm">
        Modèle
        <Select
          value={draft.model ?? ''}
          onChange={(e) => set({ model: e.target.value })}
          className={field}
        >
          <option value="">Modèle par défaut</option>
          {models.map((m) => (
            <option key={m.id} value={m.id}>
              {m.label}
            </option>
          ))}
        </Select>
      </label>
      {props.error && (
        <p role="alert" className="text-sm text-danger-fg">
          {props.error}
        </p>
      )}
      <button
        type="submit"
        disabled={props.busy}
        className="justify-self-end rounded-md bg-accent-strong px-4 py-2 text-sm font-medium text-white hover:bg-accent-hover disabled:opacity-60"
      >
        Enregistrer
      </button>
    </form>
  )
}

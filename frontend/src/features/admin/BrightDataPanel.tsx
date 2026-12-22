import { useState, type FormEvent } from 'react'
import { useBrightData, useSaveBrightData, useTestBrightData } from '../../api/admin'
import type {
  BrightDataField,
  BrightDataIn,
  BrightDataKind,
  BrightDataStatus,
} from '../../api/client'
import { Skeleton, SkeletonGroup } from '../../components/Skeleton'

type Key = keyof BrightDataIn
const INPUT =
  'mt-1 w-full rounded-md border border-line bg-bg px-2.5 py-1.5 text-sm disabled:opacity-60'
const SMALL = 'rounded-md border border-line px-2 py-1.5 text-xs hover:bg-panel-hover'

const LABELS: Record<Key, string> = {
  token: 'Jeton API',
  zone: 'Zone Web Unlocker',
  customer: 'ID client (hl_…), commun aux deux proxys',
  residential_zone: 'Zone résidentielle',
  residential_password: 'Mot de passe de la zone résidentielle',
  datacenter_zone: 'Zone datacenter',
  datacenter_password: 'Mot de passe de la zone datacenter',
  max_usd_per_day: 'Plafond de dépense par jour (USD)',
}

interface Group {
  title: string
  keys: Key[]
  kind?: BrightDataKind
  note?: string
}

const GROUPS: Group[] = [
  {
    title: 'Web Unlocker',
    keys: ['token', 'zone'],
    kind: 'unlocker',
    note: 'Le test envoie une requête facturée (≈ 0,002 $).',
  },
  {
    title: 'Proxy résidentiel',
    keys: ['customer', 'residential_zone', 'residential_password'],
    kind: 'residential',
  },
  {
    title: 'Proxy datacenter',
    keys: ['datacenter_zone', 'datacenter_password'],
    kind: 'datacenter',
  },
  { title: 'Dépense', keys: ['max_usd_per_day'] },
]

/** What the input shows when empty: a set value is never put back in the field. */
function placeholder(f: BrightDataField, cleared: boolean): string {
  if (cleared) return 'sera effacé à l’enregistrement'
  if (!f.set) return 'non configuré'
  return f.secret ? `configuré · ${f.hint ?? '…'}` : (f.hint ?? '')
}

interface FieldProps {
  field: BrightDataField
  value: string
  cleared: boolean
  locked: boolean
  onChange: (value: string) => void
  onClear: () => void
}

function Field({ field, value, cleared, locked, onChange, onClear }: FieldProps) {
  const name = field.key as Key
  const fromEnv = field.source === 'env'
  return (
    <div>
      <label className="block text-sm">
        <span>{LABELS[name]}</span>
        <input
          type={field.secret ? 'password' : 'text'}
          autoComplete={field.secret ? 'new-password' : 'off'}
          spellCheck={false}
          value={value}
          placeholder={placeholder(field, cleared)}
          disabled={fromEnv || locked}
          onChange={(e) => onChange(e.target.value)}
          className={INPUT}
        />
      </label>
      {fromEnv && <p className="mt-0.5 text-xs text-muted">Défini dans .env, prioritaire.</p>}
      {field.source === 'site' && !cleared && !locked && (
        <button
          type="button"
          onClick={onClear}
          className="mt-1 text-xs text-muted underline hover:text-fg"
          aria-label={`Effacer : ${LABELS[name]}`}
        >
          Effacer
        </button>
      )}
    </div>
  )
}

function TestButton({ kind, ready }: { kind: BrightDataKind; ready: boolean }) {
  const test = useTestBrightData()
  const r = test.data
  return (
    <div className="flex flex-wrap items-center gap-2 text-sm">
      <button
        type="button"
        onClick={() => test.mutate(kind)}
        disabled={!ready || test.isPending}
        className={`${SMALL} disabled:opacity-50`}
      >
        {test.isPending ? 'Test…' : 'Tester'}
      </button>
      {!ready && <span className="text-xs text-muted">identifiants incomplets</span>}
      {r && (
        <span role="status" className={r.ok ? 'text-success-fg' : 'text-accent-fg'}>
          {r.ok ? `ok · ${r.detail}` : `échec : ${r.detail}`}
        </span>
      )}
    </div>
  )
}

/** The credentials form on its way: one block per group of fields, as the form lays them out. */
function FormSkeleton() {
  return (
    <SkeletonGroup
      label="Chargement des identifiants…"
      className="mt-3 rounded-xl border border-line bg-panel p-4"
    >
      <div className="grid gap-5 md:grid-cols-2">
        {GROUPS.map((g) => (
          <div key={g.title} className="space-y-3">
            <Skeleton className="h-3 w-1/3" />
            {g.keys.map((k) => (
              <div key={k}>
                <Skeleton className="h-3.5 w-1/2" />
                <Skeleton className="mt-1 h-8 w-full" />
              </div>
            ))}
          </div>
        ))}
      </div>
    </SkeletonGroup>
  )
}

function NoMasterKey() {
  return (
    <div role="note" className="mt-3 rounded-lg border border-line bg-panel p-3 text-sm">
      <p>
        Pour enregistrer les identifiants ici, ajoutez une clé maître dans <code>deploy/.env</code>{' '}
        puis redémarrez la pile :
      </p>
      <pre className="mt-2 overflow-x-auto rounded bg-bg p-2 text-xs">
        {
          'echo "ARPENT_SECRET_KEY=$(openssl rand -hex 32)" >> deploy/.env\ndocker compose -f deploy/compose.yml up -d'
        }
      </pre>
    </div>
  )
}

interface GroupProps {
  group: Group
  status: BrightDataStatus
  draft: Partial<Record<Key, string>>
  cleared: Set<Key>
  onChange: (k: Key, value: string) => void
  onClear: (k: Key) => void
}

function GroupFields({ group, status, draft, cleared, onChange, onClear }: GroupProps) {
  return (
    <fieldset className="space-y-3">
      <legend className="text-xs font-medium text-muted">{group.title}</legend>
      {group.keys.map((k) => {
        const field = status.fields.find((f) => f.key === k)
        return field ? (
          <Field
            key={k}
            field={field}
            value={draft[k] ?? ''}
            cleared={cleared.has(k)}
            locked={!status.encryption_ready}
            onChange={(v) => onChange(k, v)}
            onClear={() => onClear(k)}
          />
        ) : null
      })}
      {group.kind && <TestButton kind={group.kind} ready={status.backends[group.kind]} />}
      {group.note && <p className="text-xs text-muted">{group.note}</p>}
    </fieldset>
  )
}

/** Holds what was typed until « Enregistrer »: only changed fields are sent. */
function CredentialsForm({ status }: { status: BrightDataStatus }) {
  const save = useSaveBrightData()
  const [draft, setDraft] = useState<Partial<Record<Key, string>>>({})
  const [cleared, setCleared] = useState<Set<Key>>(new Set())
  const changes: BrightDataIn = { ...draft }
  for (const k of cleared) changes[k] = ''
  const dirty = Object.keys(changes).length > 0

  function edit(k: Key, value: string) {
    setDraft((d) => {
      const next = { ...d }
      // An emptied field means « unchanged », not « erase »: erasing is its own button.
      if (value === '') delete next[k]
      else next[k] = value
      return next
    })
    setCleared((c) => new Set([...c].filter((x) => x !== k)))
  }

  function submit(e: FormEvent) {
    e.preventDefault()
    save.mutate(changes, {
      onSuccess: () => {
        setDraft({})
        setCleared(new Set())
      },
    })
  }

  return (
    <form onSubmit={submit} className="mt-3 rounded-xl border border-line bg-panel p-4">
      <div className="grid gap-5 md:grid-cols-2">
        {GROUPS.map((g) => (
          <GroupFields
            key={g.title}
            group={g}
            status={status}
            draft={draft}
            cleared={cleared}
            onChange={edit}
            onClear={(k) => setCleared((c) => new Set(c).add(k))}
          />
        ))}
      </div>
      <div className="mt-4 flex flex-wrap items-center gap-3">
        <button
          type="submit"
          disabled={!dirty || !status.encryption_ready || save.isPending}
          className="rounded-md bg-accent-strong px-3 py-2 text-sm font-medium text-white hover:bg-accent-hover disabled:opacity-60"
        >
          {save.isPending ? 'Enregistrement…' : 'Enregistrer'}
        </button>
        {save.isSuccess && !dirty && (
          <span role="status" className="text-sm text-success-fg">
            Enregistré.
          </span>
        )}
        {save.isError && (
          <span role="alert" className="text-sm text-accent-fg">
            {save.error.message}
          </span>
        )}
      </div>
    </form>
  )
}

/** BrightData credentials: typed here, stored encrypted, never shown again. */
export function BrightDataPanel() {
  const status = useBrightData()
  const s = status.data
  return (
    <section aria-labelledby="admin-brightdata" className="mt-8">
      <h2 id="admin-brightdata" className="text-sm font-semibold text-muted">
        BrightData
      </h2>
      <p className="mt-1 text-sm text-muted">
        Sert au serveur MCP, à l’indexation, à la recherche en direct de l’assistant pour les
        comptes admin et à la relecture des prix des favoris de tous, sous le plafond journalier.
        Les valeurs sont chiffrées sur le serveur et ne sont jamais réaffichées.
      </p>
      {status.isPending && <FormSkeleton />}
      {status.isError && (
        <p role="alert" className="mt-2 text-sm">
          Les identifiants BrightData ne se chargent pas.
        </p>
      )}
      {s && !s.encryption_ready && <NoMasterKey />}
      {s && s.encryption_ready && !s.readable && (
        <p role="alert" className="mt-3 text-sm text-accent-fg">
          Le fichier des identifiants ne s’ouvre pas avec la clé actuelle (ARPENT_SECRET_KEY a
          changé ?). Rétablissez l’ancienne clé, ou supprimez le fichier et saisissez-les à nouveau.
        </p>
      )}
      {s && <CredentialsForm status={s} />}
    </section>
  )
}

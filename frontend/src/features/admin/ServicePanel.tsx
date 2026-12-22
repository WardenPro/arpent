import { CircleAlert, CircleCheck } from 'lucide-react'
import { useState, type FormEvent, type ReactNode } from 'react'
import { useRenameModel, useServiceStatus, useTestProvider } from '../../api/admin'
import type { PriceWatch, ServiceStatus } from '../../api/client'
import { Skeleton, SkeletonGroup } from '../../components/Skeleton'
import { formatCount, formatMessageTime } from '../../lib/format'

const USD = new Intl.NumberFormat('fr-FR', { style: 'currency', currency: 'USD' })
// A page costs $0.0015: two decimals would show a spend of nothing.
const CENTS = new Intl.NumberFormat('fr-FR', {
  style: 'currency',
  currency: 'USD',
  maximumFractionDigits: 4,
})
const DATABASES: Record<string, string> = {
  listings_db: 'Annonces (listings.db)',
  dvf_db: 'Ventes DVF',
  frontend: 'Site compilé',
}

/** The status panel on its way, drawn in the same two columns. */
function StatusSkeleton() {
  return (
    <SkeletonGroup
      label="Vérification du service…"
      className="mt-3 grid gap-5 rounded-xl border border-line bg-panel p-4 md:grid-cols-2"
    >
      <div className="space-y-3">
        <Skeleton className="h-3 w-1/3" />
        {[0, 1, 2].map((i) => (
          <Skeleton key={i} className="h-3.5 w-3/4" />
        ))}
      </div>
      <div className="space-y-4">
        <div className="space-y-3">
          {[0, 1, 2, 3].map((i) => (
            <Skeleton key={i} className="h-3.5 w-1/2" />
          ))}
        </div>
        <Skeleton className="h-3.5 w-3/4" />
      </div>
    </SkeletonGroup>
  )
}

function State({ ok, children }: { ok: boolean; children: ReactNode }) {
  const Icon = ok ? CircleCheck : CircleAlert
  return (
    <li className="flex items-center gap-2 text-sm">
      <Icon size={15} aria-hidden="true" className={ok ? 'text-success-fg' : 'text-accent-fg'} />
      <span>{children}</span>
      <span className="sr-only">{ok ? ' : en service' : ' : en panne'}</span>
    </li>
  )
}

/** « Tester » sends one tiny real request to that model; the result shows inline.
 *  « Changer » gives the model its provider's new name (a free variant withdrawn,
 *  a newer version), the name the picker shows and whether it reads images (a
 *  pasted image is then sent to it): same settings otherwise, and the model is
 *  tested right away. */
function ModelTest({ model, label, vision }: { model: string; label: string; vision: boolean }) {
  const test = useTestProvider()
  const rename = useRenameModel()
  const [editing, setEditing] = useState(false)
  const provider = model.slice(0, model.indexOf('/') + 1)
  const [name, setName] = useState(model.slice(provider.length))
  const [shown, setShown] = useState(label)
  const [seesImages, setSeesImages] = useState(vision)
  const result = test.data

  function save(e: FormEvent) {
    // Stryker disable next-line CallExpression: jsdom does not navigate on a submit; a browser would reload the page
    e.preventDefault()
    const next = name.trim()
    const nextLabel = shown.trim()
    rename.mutate(
      {
        model,
        name: next,
        ...(nextLabel !== label && { label: nextLabel }),
        ...(seesImages !== vision && { vision: seesImages }),
      },
      {
        onSuccess: () => {
          setEditing(false)
          test.mutate(provider + next)
        },
      },
    )
  }

  if (editing) {
    return (
      <li>
        <form onSubmit={save} className="flex flex-wrap items-center gap-2 text-sm">
          <label htmlFor={`model-${model}`} className="sr-only">
            Nouveau nom du modèle
          </label>
          <code className="text-xs">{provider}</code>
          <input
            id={`model-${model}`}
            value={name}
            onChange={(e) => setName(e.target.value)}
            required
            maxLength={100}
            autoFocus
            className="min-w-48 flex-1 rounded-md border border-line bg-transparent px-2 py-1 font-mono text-xs"
          />
          <label htmlFor={`label-${model}`} className="text-xs text-muted">
            Nom affiché
          </label>
          <input
            id={`label-${model}`}
            value={shown}
            onChange={(e) => setShown(e.target.value)}
            required
            maxLength={40}
            className="w-40 rounded-md border border-line bg-transparent px-2 py-1 text-xs"
          />
          <label className="flex items-center gap-1 text-xs text-muted">
            <input
              type="checkbox"
              checked={seesImages}
              onChange={(e) => setSeesImages(e.target.checked)}
            />
            Lit les images
          </label>
          <button
            type="submit"
            disabled={rename.isPending || !name.trim() || !shown.trim()}
            className="rounded-md border border-line px-2 py-1.5 text-xs hover:bg-panel-hover disabled:opacity-50"
          >
            {rename.isPending ? 'Enregistrement…' : 'Enregistrer'}
          </button>
          <button
            type="button"
            onClick={() => {
              setEditing(false)
              rename.reset()
            }}
            className="rounded-md px-2 py-1.5 text-xs text-muted hover:bg-panel-hover"
          >
            Annuler
          </button>
          {rename.isError && (
            <span role="alert" className="w-full text-accent-fg">
              {rename.error.message}
            </span>
          )}
        </form>
      </li>
    )
  }

  return (
    <li className="flex flex-wrap items-center gap-2 text-sm">
      <span>{label}</span>
      <code className="text-xs text-muted">{model}</code>
      {vision && <span className="text-xs text-muted">lit les images</span>}
      <button
        type="button"
        onClick={() => test.mutate(model)}
        disabled={test.isPending}
        className="rounded-md border border-line px-2 py-1.5 text-xs hover:bg-panel-hover disabled:opacity-50"
      >
        {test.isPending ? 'Test…' : 'Tester la connexion'}
      </button>
      <button
        type="button"
        onClick={() => {
          test.reset()
          setName(model.slice(provider.length))
          setShown(label)
          setSeesImages(vision)
          setEditing(true)
        }}
        aria-label={`Changer le modèle ${model}`}
        className="rounded-md border border-line px-2 py-1.5 text-xs hover:bg-panel-hover"
      >
        Changer
      </button>
      {result && (
        <span role="status" className={result.ok ? 'text-success-fg' : 'text-accent-fg'}>
          {result.ok ? `répond (${result.duration_ms} ms)` : `échec : ${result.error ?? '?'}`}
        </span>
      )}
    </li>
  )
}

function Providers({ status }: { status: ServiceStatus }) {
  return (
    <div>
      <h3 className="text-xs font-medium text-muted">Fournisseurs d’IA</h3>
      {status.providers.length === 0 && (
        <p className="mt-1 text-sm">Aucun fournisseur configuré.</p>
      )}
      <ul className="mt-2 space-y-1">
        {status.providers.flatMap((p) =>
          // Keyed by place, not name: a renamed model keeps its row and its test.
          p.models.map((m, i) => (
            <ModelTest
              // Stryker disable next-line StringLiteral: equal keys only make React warn, each row still renders
              key={`${p.name}#${i}`}
              model={m}
              label={p.labels[i] ?? m}
              vision={p.vision[i] ?? false}
            />
          )),
        )}
      </ul>
      {status.problems.length > 0 && (
        <ul aria-label="Problèmes de configuration" className="mt-2 space-y-1">
          {status.problems.map((p) => (
            <State key={p} ok={false}>
              {p}
            </State>
          ))}
        </ul>
      )}
    </div>
  )
}

/** Why the re-reading is not reading; null when it is. */
function whyStopped(w: PriceWatch): string | null {
  switch (w.stopped) {
    case 'off':
      return 'Coupée : son plafond est à 0.'
    case 'invalid':
      return 'Coupée : ARPENT_PRICE_WATCH_USD_PER_DAY n’est pas un nombre positif.'
    case 'unconfigured':
      return 'À l’arrêt : BrightData n’est pas configuré.'
    case 'unreachable':
      return 'À l’arrêt : serveur MCP injoignable. Nouvel essai à la prochaine passe.'
    case 'ceiling':
      return 'Arrêtée pour aujourd’hui : son plafond est atteint.'
    case 'global_ceiling':
      return 'Arrêtée pour aujourd’hui : le plafond BrightData du site est atteint.'
    case 'blocked':
      return `En pause${w.paused_until ? ` jusqu’à ${formatMessageTime(w.paused_until)}` : ''} : trois pages refusées de suite.`
    // Stryker disable next-line ConditionalExpression: undefined says no reason either
    default:
      return null
  }
}

/** The worker's own re-reading of prices: what it did today, and why it stopped. */
function PriceWatchLines({ watch }: { watch: PriceWatch | null | undefined }) {
  const why = watch && whyStopped(watch)
  return (
    <div className="space-y-1">
      <h3 className="text-xs font-medium text-muted">Relecture des prix</h3>
      {watch ? (
        <>
          <p className="text-sm">
            Relus aujourd’hui : {formatCount(watch.favorites, 'favori', 'favoris')} et{' '}
            {formatCount(watch.areas, 'zone de recherche', 'zones de recherche')} —{' '}
            {CENTS.format(watch.spent_usd)} sur {CENTS.format(watch.ceiling_usd)}
          </p>
          {why && <p className="text-sm text-accent-fg">{why}</p>}
          <p className="text-xs text-muted">
            Dernière passe : {formatMessageTime(watch.last_pass_at)}
          </p>
        </>
      ) : (
        <p className="text-sm">Aucune passe pour l’instant : le worker n’a pas encore tourné.</p>
      )}
    </div>
  )
}

/** Providers, MCP server, databases and BrightData spend, as of page load. */
export function ServicePanel() {
  const status = useServiceStatus()
  const s = status.data
  return (
    <section aria-labelledby="admin-status" className="mt-8">
      <h2 id="admin-status" className="text-sm font-semibold text-muted">
        État du service
      </h2>
      {status.isPending && <StatusSkeleton />}
      {status.isError && (
        <p role="alert" className="mt-2 text-sm">
          L’état ne se charge pas.
        </p>
      )}
      {s && (
        <div className="mt-3 grid gap-5 rounded-xl border border-line bg-panel p-4 md:grid-cols-2">
          <Providers status={s} />
          <div className="space-y-4">
            <p className="text-sm">
              {s.release ? `Arpent ${s.release}` : 'Version non renseignée'}
            </p>
            <ul className="space-y-1">
              <State ok={s.mcp.ok}>
                Serveur MCP {s.mcp.ok ? `(${s.mcp.tools} outils)` : 'injoignable'}
              </State>
              {Object.entries(s.databases).map(([key, ok]) => (
                <State key={key} ok={ok}>
                  {DATABASES[key] ?? key}
                </State>
              ))}
            </ul>
            <p className="text-sm">
              BrightData aujourd’hui : {USD.format(s.brightdata_today_usd)}
              {s.brightdata_max_usd != null && ` sur ${USD.format(s.brightdata_max_usd)}`}
            </p>
            <PriceWatchLines watch={s.price_watch} />
          </div>
        </div>
      )}
    </section>
  )
}

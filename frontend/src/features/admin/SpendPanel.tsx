import { useState } from 'react'
import { useSpend } from '../../api/admin'
import type { RunSpend, SpendLine } from '../../api/client'
import { Select } from '../../components/Select'
import { Skeleton, SkeletonGroup } from '../../components/Skeleton'

// A run costs a few cents: two decimals would show it as zero.
const USD = new Intl.NumberFormat('fr-FR', {
  style: 'currency',
  currency: 'USD',
  minimumFractionDigits: 2,
  maximumFractionDigits: 4,
})
const PERCENT = new Intl.NumberFormat('fr-FR', { style: 'percent', maximumFractionDigits: 0 })
const WHEN = new Intl.DateTimeFormat('fr-FR', { dateStyle: 'short', timeStyle: 'short' })
const PERIODS = [7, 30, 90]
const STATUS: Record<string, string> = {
  queued: 'en attente',
  running: 'en cours',
  done: 'terminé',
  error: 'échec',
  stopped: 'arrêté',
}
const HEAD = 'py-1 pr-3 text-left text-xs font-medium text-muted'

/** The period's figures on their way: a summary line, then rows for the agents. */
function SpendSkeleton() {
  return (
    <SkeletonGroup label="Calcul du coût…" className="mt-2">
      <Skeleton className="h-3.5 w-2/3" />
      <div className="mt-3 space-y-3">
        {[0, 1, 2].map((i) => (
          <Skeleton key={i} className="h-3.5 w-full" />
        ))}
      </div>
    </SkeletonGroup>
  )
}

/** The figures every row shows: calls, share of input read from the cache, cost. */
function Figures({ line }: { line: SpendLine }) {
  return (
    <>
      <td className="py-1.5 pr-3 tabular-nums">{line.calls}</td>
      <td className="py-1.5 pr-3 tabular-nums">{PERCENT.format(line.cache_rate)}</td>
      <td className="py-1.5 tabular-nums">{USD.format(line.cost_usd)}</td>
    </>
  )
}

function Runs({ runs }: { runs: RunSpend[] }) {
  return (
    <table className="w-full text-sm">
      <caption className="sr-only">Coût par run, les plus récents d’abord</caption>
      <thead>
        <tr>
          <th scope="col" className={HEAD}>
            Lancé le
          </th>
          <th scope="col" className={HEAD}>
            Agent
          </th>
          <th scope="col" className={HEAD}>
            Statut
          </th>
          <th scope="col" className={HEAD}>
            Appels
          </th>
          <th scope="col" className={HEAD}>
            Cache
          </th>
          <th scope="col" className={HEAD}>
            Coût
          </th>
        </tr>
      </thead>
      <tbody>
        {runs.map((run) => (
          <tr key={run.id} className="border-t border-line">
            <td className="py-1.5 pr-3 whitespace-nowrap">
              {WHEN.format(new Date(run.created_at * 1000))}
            </td>
            <td className="py-1.5 pr-3">{run.label}</td>
            <td className="py-1.5 pr-3">{STATUS[run.status] ?? run.status}</td>
            <Figures line={run} />
          </tr>
        ))}
      </tbody>
    </table>
  )
}

/**
 * What the assistant cost over a period, per agent and per recent run, and how much
 * of its input came back from the prompt cache. Costs use the prices of providers.yaml.
 */
export function SpendPanel() {
  const [days, setDays] = useState(30)
  const spend = useSpend(days)
  const data = spend.data
  return (
    <section aria-labelledby="admin-spend" className="mt-8">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-2">
        <h2 id="admin-spend" className="text-sm font-semibold text-muted">
          Coût de l’assistant
        </h2>
        <div className="flex items-center gap-2 text-xs text-muted">
          <label htmlFor="spend-days">Période</label>
          <Select
            id="spend-days"
            value={days}
            onChange={(e) => setDays(Number(e.target.value))}
            className="rounded-md border border-line bg-transparent px-2 py-1 text-xs"
          >
            {PERIODS.map((d) => (
              <option key={d} value={d}>
                {d} jours
              </option>
            ))}
          </Select>
        </div>
      </div>
      {spend.isPending && <SpendSkeleton />}
      {spend.isError && <p className="mt-2 text-sm text-accent-fg">Coût indisponible.</p>}
      {data && data.total.calls === 0 && (
        <p className="mt-2 text-sm text-muted">Aucun appel sur la période.</p>
      )}
      {data && data.total.calls > 0 && (
        <>
          <p className="mt-2 text-sm">
            {data.total.calls} appel{data.total.calls > 1 ? 's' : ''} ·{' '}
            {USD.format(data.total.cost_usd)}
            {' · '}
            {PERCENT.format(data.total.cache_rate)} des tokens d’entrée relus du cache
          </p>
          {/* A wide table scrolls inside its box: the box must be reachable by keyboard. */}
          <div
            role="region"
            aria-label="Coût par agent"
            tabIndex={0}
            className="relative mt-3 overflow-x-auto"
          >
            <table className="w-full text-sm">
              <caption className="sr-only">Coût par agent, le plus cher d’abord</caption>
              <thead>
                <tr>
                  <th scope="col" className={HEAD}>
                    Agent
                  </th>
                  <th scope="col" className={HEAD}>
                    Appels
                  </th>
                  <th scope="col" className={HEAD}>
                    Cache
                  </th>
                  <th scope="col" className={HEAD}>
                    Coût
                  </th>
                </tr>
              </thead>
              <tbody>
                {data.agents.map((line) => (
                  <tr key={line.label} className="border-t border-line">
                    <th scope="row" className="py-1.5 pr-3 text-left font-normal">
                      {line.label}
                    </th>
                    <Figures line={line} />
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {data.runs.length > 0 && (
            <div
              role="region"
              aria-label="Coût par run"
              tabIndex={0}
              className="relative mt-4 overflow-x-auto"
            >
              <Runs runs={data.runs} />
            </div>
          )}
        </>
      )}
      <p className="mt-2 text-xs text-muted">
        Coûts calculés avec les prix de providers.yaml : un modèle sans prix compte 0 $.
      </p>
    </section>
  )
}

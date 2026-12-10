import { useEffect, useId, useRef, useState, type KeyboardEvent } from 'react'
import type { ChartBlock, ChartSeries } from '../../api/chats'
import { formatValue, niceTicks } from './chartScale'

const HEIGHT = 200
const PAD = { top: 10, right: 12, bottom: 24, left: 48 }
/** The categorical slots of styles.css (`--series-N`), validated for light and dark. */
const SLOTS = 5

function lastKnown(values: (number | null)[], upTo: number): number | null {
  for (let i = upTo; i >= 0; i--) if (values[i] != null) return i
  return null
}

function firstKnown(values: (number | null)[]): number | null {
  const i = values.findIndex((v) => v != null)
  return i < 0 ? null : i
}

/** Which x labels to print: a year's first quarter when the axis is quarters, else a few evenly. */
function xTicks(x: string[]): number[] {
  const years = x.map((l, i) => (/^T1 \d{4}$/.test(l) ? i : -1)).filter((i) => i >= 0)
  if (years.length >= 2) return years
  const every = Math.max(1, Math.ceil(x.length / 6))
  return x.map((_, i) => i).filter((i) => i % every === 0)
}

function xLabel(label: string): string {
  return /^T1 \d{4}$/.test(label) ? label.slice(3) : label
}

/**
 * A chart in the answer (« Prix médian au m² des appartements, Bordeaux »).
 * One axis, thin lines with gaps where a quarter has too few sales, a legend
 * that gives each line's value and its change; a crosshair follows the
 * pointer or ← →, and the figures are in a table below for whoever does not
 * read the plot. Colours follow the series' place in its view, never its rank.
 */
export function ChartBlockView({ block }: { block: ChartBlock }) {
  const views = block.views.filter((v) => v.series.length > 0)
  const [tab, setTab] = useState(0)
  const view = views[Math.min(tab, views.length - 1)]
  const titleId = useId()
  const [focus, setFocus] = useState<number | null>(null)
  const box = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(640)

  useEffect(() => {
    const el = box.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(([entry]) => {
      if (entry) setWidth(Math.max(240, Math.round(entry.contentRect.width)))
    })
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  const series = (view?.series ?? []).slice(0, SLOTS)
  const n = block.x.length
  const known = series.flatMap((s) => s.values.filter((v): v is number => v != null))
  const bar = block.kind === 'bar'
  const ticks =
    known.length === 0
      ? [0, 1]
      : niceTicks(bar ? Math.min(0, ...known) : Math.min(...known), Math.max(...known))
  if (!view || n === 0) return null

  const yMin = ticks[0]!
  const yMax = ticks[ticks.length - 1]!
  const plotW = width - PAD.left - PAD.right
  const plotH = HEIGHT - PAD.top - PAD.bottom
  const band = plotW / n
  const xAt = (i: number) =>
    PAD.left + (bar ? band * (i + 0.5) : n === 1 ? plotW / 2 : (plotW * i) / (n - 1))
  const yAt = (v: number) => PAD.top + plotH - ((v - yMin) / (yMax - yMin || 1)) * plotH
  const at = focus ?? n - 1
  const unit = block.unit ?? ''

  const pick = (clientX: number) => {
    const rect = box.current?.getBoundingClientRect()
    if (!rect) return
    const px = clientX - rect.left - PAD.left
    const i = bar ? Math.floor(px / band) : Math.round((px / (plotW || 1)) * (n - 1))
    setFocus(Math.max(0, Math.min(n - 1, i)))
  }
  const onKey = (e: KeyboardEvent) => {
    if (e.key === 'ArrowLeft') setFocus(Math.max(0, at - 1))
    else if (e.key === 'ArrowRight') setFocus(Math.min(n - 1, at + 1))
    else if (e.key === 'Home') setFocus(0)
    else if (e.key === 'End') setFocus(n - 1)
    else if (e.key === 'Escape') setFocus(null)
    else return
    e.preventDefault()
  }
  const summary = series
    .map((s) => {
      const i = lastKnown(s.values, n - 1)
      return i == null ? s.name : `${s.name} : ${formatValue(s.values[i]!, unit)} (${block.x[i]})`
    })
    .join(', ')

  return (
    <figure
      aria-labelledby={titleId}
      className="rounded-xl border border-line bg-panel p-4 sm:p-5"
      data-testid="chart-block"
    >
      <figcaption>
        <p id={titleId} className="font-semibold">
          {block.title}
        </p>
        {block.subtitle && <p className="mt-0.5 text-sm text-muted">{block.subtitle}</p>}
      </figcaption>
      {views.length > 1 && (
        <div
          role="group"
          aria-label="Vue du graphique"
          className="mt-4 inline-flex rounded-lg bg-panel-hover p-1"
        >
          {views.map((v, i) => (
            <button
              key={v.label}
              type="button"
              aria-pressed={i === tab}
              onClick={() => {
                setTab(i)
                setFocus(null)
              }}
              className={`rounded-md px-3 py-1 text-sm ${
                i === tab
                  ? 'bg-bg font-medium text-accent-fg shadow-sm'
                  : 'text-muted hover:text-fg'
              }`}
            >
              {v.label}
            </button>
          ))}
        </div>
      )}
      <div className="mt-4 flex items-baseline justify-between gap-2 text-sm text-muted">
        <span>{block.measure ?? (unit ? `En ${unit}` : '')}</span>
        <span aria-live="polite">{block.x[at]}</span>
      </div>
      <ul className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-sm" aria-label="Légende">
        {series.map((s, k) => (
          <LegendItem key={s.name} series={s} slot={k} at={at} x={block.x} unit={unit} bar={bar} />
        ))}
      </ul>
      <div
        ref={box}
        className="relative mt-3 touch-pan-y"
        onPointerMove={(e) => pick(e.clientX)}
        onPointerDown={(e) => pick(e.clientX)}
        onPointerLeave={() => setFocus(null)}
      >
        <svg
          role="img"
          aria-label={`${block.title}. Dernières valeurs : ${summary}.`}
          tabIndex={0}
          onKeyDown={onKey}
          onBlur={() => setFocus(null)}
          width="100%"
          height={HEIGHT}
          viewBox={`0 0 ${width} ${HEIGHT}`}
          className="block overflow-visible rounded focus-visible:outline-2 focus-visible:outline-accent"
        >
          {ticks.map((t) => (
            <g key={t}>
              <line
                x1={PAD.left}
                x2={width - PAD.right}
                y1={yAt(t)}
                y2={yAt(t)}
                className="stroke-line"
                strokeWidth={1}
              />
              <text
                x={PAD.left - 8}
                y={yAt(t)}
                textAnchor="end"
                dominantBaseline="middle"
                className="fill-muted text-[11px]"
              >
                {formatValue(t)}
              </text>
            </g>
          ))}
          {xTicks(block.x).map((i) => (
            <text
              key={i}
              x={xAt(i)}
              y={HEIGHT - 6}
              textAnchor={!bar && i === 0 ? 'start' : 'middle'}
              className="fill-muted text-[11px]"
            >
              {xLabel(block.x[i]!)}
            </text>
          ))}
          {bar ? (
            <Bars
              series={series}
              band={band}
              xAt={xAt}
              yAt={yAt}
              zero={yAt(Math.max(0, yMin))}
              at={focus}
            />
          ) : (
            <>
              {focus != null && (
                <line
                  x1={xAt(focus)}
                  x2={xAt(focus)}
                  y1={PAD.top}
                  y2={PAD.top + plotH}
                  className="stroke-muted"
                  strokeWidth={1}
                />
              )}
              {series.map((s, k) => (
                <Line key={s.name} series={s} slot={k} xAt={xAt} yAt={yAt} at={at} />
              ))}
            </>
          )}
        </svg>
      </div>
      <p className="mt-3 text-xs text-muted">
        {[block.source && `Source : ${block.source}`, block.caveat].filter(Boolean).join(' · ')}
      </p>
      <details className="mt-2 text-xs">
        <summary className="cursor-pointer text-muted hover:text-fg">Voir les données</summary>
        {/* Scrolls on its own: reachable by keyboard, named for a screen reader. */}
        <div
          tabIndex={0}
          role="region"
          aria-label={`Données : ${block.title}`}
          className="mt-2 max-h-64 overflow-auto rounded focus-visible:outline-2 focus-visible:outline-accent"
        >
          <table className="w-full border-collapse text-left">
            <caption className="sr-only">{block.title}</caption>
            <thead>
              <tr>
                <th scope="col" className="border-b border-line py-1 pr-3 font-medium">
                  {view.label || 'Libellé'}
                </th>
                {series.map((s) => (
                  <th
                    key={s.name}
                    scope="col"
                    className="border-b border-line py-1 pr-3 font-medium"
                  >
                    {s.name}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {block.x.map((label, i) => (
                <tr key={label}>
                  <th scope="row" className="py-0.5 pr-3 font-normal text-muted">
                    {label}
                  </th>
                  {series.map((s) => (
                    <td key={s.name} className="py-0.5 pr-3 tabular-nums">
                      {s.values[i] == null ? '—' : formatValue(s.values[i]!, unit)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </figure>
  )
}

const color = (slot: number) => `var(--series-${(slot % SLOTS) + 1})`

function LegendItem({
  series,
  slot,
  at,
  x,
  unit,
  bar,
}: {
  series: ChartSeries
  slot: number
  at: number
  x: string[]
  unit: string
  bar: boolean
}) {
  const i = lastKnown(series.values, at)
  const first = firstKnown(series.values)
  const value = i == null ? null : series.values[i]!
  const from = first == null ? null : series.values[first]!
  const change =
    !bar && value != null && from && first != null && i != null && i > first
      ? Math.round(((value - from) * 100) / from)
      : null
  return (
    <li className="flex items-center gap-2">
      <svg width="14" height="4" aria-hidden className="shrink-0">
        {bar ? (
          <rect width="14" height="4" rx="1" style={{ fill: color(slot) }} />
        ) : (
          <line x1="0" x2="14" y1="2" y2="2" strokeWidth="2" style={{ stroke: color(slot) }} />
        )}
      </svg>
      <span>{series.name}</span>
      <span className="font-semibold tabular-nums">
        {value == null ? '—' : formatValue(value, unit)}
      </span>
      {change != null && (
        <span className="text-muted">
          {change > 0 ? '+' : change < 0 ? '−' : ''}
          {Math.abs(change)} % depuis {x[first!]}
        </span>
      )}
    </li>
  )
}

function Line({
  series,
  slot,
  xAt,
  yAt,
  at,
}: {
  series: ChartSeries
  slot: number
  xAt: (i: number) => number
  yAt: (v: number) => number
  at: number
}) {
  // A quarter without enough sales breaks the line: the gap is the data.
  const runs: string[] = []
  let current = ''
  series.values.forEach((v, i) => {
    if (v == null) {
      if (current) runs.push(current)
      current = ''
      return
    }
    current += `${current ? 'L' : 'M'}${xAt(i).toFixed(1)},${yAt(v).toFixed(1)}`
  })
  if (current) runs.push(current)
  const i = lastKnown(series.values, at)
  const lone = series.values.map((v, k) =>
    v != null && series.values[k - 1] == null && series.values[k + 1] == null ? k : -1,
  )
  return (
    <g style={{ stroke: color(slot), fill: color(slot) }}>
      {runs.map((d, k) => (
        <path
          key={k}
          d={d}
          fill="none"
          strokeWidth={2}
          strokeLinejoin="round"
          strokeLinecap="round"
        />
      ))}
      {lone
        .filter((k) => k >= 0 && k !== i)
        .map((k) => (
          <circle key={k} cx={xAt(k)} cy={yAt(series.values[k]!)} r={2.5} stroke="none" />
        ))}
      {i != null && (
        <circle
          cx={xAt(i)}
          cy={yAt(series.values[i]!)}
          r={4}
          strokeWidth={2}
          className="stroke-panel"
        />
      )}
    </g>
  )
}

function Bars({
  series,
  band,
  xAt,
  yAt,
  zero,
  at,
}: {
  series: ChartSeries[]
  band: number
  xAt: (i: number) => number
  yAt: (v: number) => number
  zero: number
  at: number | null
}) {
  const inner = Math.min(band * 0.7, 28 * series.length)
  const w = Math.max(2, inner / series.length - 2)
  return (
    <g>
      {series.map((s, k) =>
        s.values.map((v, i) => {
          if (v == null) return null
          const x = xAt(i) - inner / 2 + k * (w + 2)
          const y = Math.min(yAt(v), zero)
          const h = Math.max(1, Math.abs(zero - yAt(v)))
          return (
            <rect
              key={`${k}-${i}`}
              x={x}
              y={y}
              width={w}
              height={h}
              rx={Math.min(4, w / 2)}
              style={{ fill: color(k) }}
              opacity={at == null || at === i ? 1 : 0.45}
            />
          )
        }),
      )}
    </g>
  )
}

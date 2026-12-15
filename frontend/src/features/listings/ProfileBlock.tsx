import type { ListingFull } from '../../api/client'
import { useEnvirons } from '../../api/listings'
import { Skeleton, SkeletonGroup } from '../../components/Skeleton'
import { edges, profile, vertex, type Axis } from './profile'

/**
 * « Profil du bien » — the ad at a glance: a radar with one branch per axis
 * of `profile`, and under it the same eight notes as text, each with the fact
 * it rests on. The list carries everything the drawing says; the drawing only
 * gives the shape.
 *
 * Its « Environs » come from the query the blocks below already run (one
 * request for both). Should it fail, the three axes of the ad itself still
 * stand and the five others read « non noté ».
 */
export function ProfileBlock({ listing }: { listing: ListingFull }) {
  const query = useEnvirons(listing.id)
  if (query.isPending) return <ProfileSkeleton />
  const axes = profile(listing, query.data)
  // Nothing to draw and eight « non noté » to read: the block says nothing.
  if (axes.every((a) => a.score === null)) return null
  return (
    <section aria-labelledby="profil">
      <h2 id="profil" className="mb-2 text-lg font-semibold">
        Profil du bien
      </h2>
      <div className="flex flex-col gap-4 rounded-xl border border-line bg-panel p-4 text-sm">
        <div className="grid grid-cols-1 items-center gap-4 @3xl:grid-cols-[300px_minmax(0,1fr)]">
          <Radar axes={axes} />
          <ul aria-label="Les huit notes du profil" className="divide-y divide-line">
            {axes.map((axis) => (
              <li key={axis.key} className="flex flex-wrap items-baseline gap-x-3 py-1.5">
                <span className="w-24 shrink-0 font-medium">{axis.label}</span>
                <span className="w-16 shrink-0 font-semibold tabular-nums">{value(axis)}</span>
                <span className="min-w-40 flex-1 text-muted">{axis.basis}</span>
              </li>
            ))}
          </ul>
        </div>
        <p className="text-xs text-muted">
          Plus la forme est large, mieux c’est. Huit notes de natures différentes : pas de note
          globale. Un axe en pointillé n’est pas noté, faute de donnée.
        </p>
        <details className="text-xs text-muted">
          <summary className="cursor-pointer font-medium text-fg/85">
            Comment ces notes sont calculées
          </summary>
          <dl className="mt-2 flex flex-col gap-1.5">
            {axes.map((axis) => (
              <div key={axis.key}>
                <dt className="inline font-medium text-fg/85">{axis.label} : </dt>
                <dd className="inline">{axis.rule}</dd>
              </div>
            ))}
          </dl>
        </details>
      </div>
    </section>
  )
}

/** « 67/100 », or « non noté »: an axis without data is neither 0 nor 50. */
function value(axis: Axis): string {
  return axis.score === null ? 'non noté' : `${axis.score}/100`
}

function ProfileSkeleton() {
  return (
    <SkeletonGroup label="Chargement du profil du bien" className="flex flex-col gap-2">
      <Skeleton className="h-5 w-36" />
      <Skeleton className="h-64 w-full rounded-xl" />
    </SkeletonGroup>
  )
}

// The drawing's own units: a 360 × 300 box, the octagon in its middle.
const CX = 180
const CY = 150
const R = 92
// How far past the octagon an axis' name sits.
const LABEL = 14
const RINGS = [25, 50, 75, 100]

/** A note on its axis, in the drawing's units. */
function at(index: number, score: number, count: number): [number, number] {
  const [x, y] = vertex(index, score, count)
  return [CX + R * x, CY + R * y]
}

const xy = ([x, y]: [number, number]) => `${x.toFixed(1)},${y.toFixed(1)}`

/**
 * The octagon. The grid stays quiet (four rings, eight spokes); the shape is
 * one outline with a dot per note. An axis without a note has no dot, a
 * dashed spoke, and the outline jumps over it with a dashed edge: it never
 * falls to the centre as a 0 would.
 */
function Radar({ axes }: { axes: Axis[] }) {
  const count = axes.length
  const scored = axes.flatMap((a, i) => (a.score === null ? [] : [{ i, score: a.score }]))
  const summary = axes
    .map((a) => `${a.label} ${a.score === null ? 'non noté' : `${a.score} sur 100`}`)
    .join(', ')
  return (
    <svg
      viewBox="0 0 360 300"
      role="img"
      aria-label={`Profil du bien, ${scored.length} axes notés sur ${count} : ${summary}`}
      className="mx-auto w-full max-w-[360px]"
    >
      {RINGS.map((ring) => (
        <polygon
          key={ring}
          data-ring={ring}
          points={axes.map((_, i) => xy(at(i, ring, count))).join(' ')}
          className="fill-none stroke-line"
        />
      ))}
      {axes.map((a, i) => (
        <line
          key={a.key}
          data-spoke={a.key}
          x1={CX}
          y1={CY}
          x2={at(i, 100, count)[0]}
          y2={at(i, 100, count)[1]}
          strokeDasharray={a.score === null ? '3 4' : undefined}
          className={a.score === null ? 'stroke-muted' : 'stroke-line'}
        />
      ))}
      {/* The scale, once, beside the top spoke; a halo keeps it legible over the lines. */}
      {[50, 100].map((tick) => (
        <text
          key={tick}
          data-tick={tick}
          x={CX - 6}
          y={at(0, tick, count)[1] + 3}
          textAnchor="end"
          paintOrder="stroke"
          strokeWidth={3}
          className="fill-muted stroke-panel text-[10px]"
        >
          {tick}
        </text>
      ))}
      {scored.length >= 3 && (
        <polygon
          data-shape
          points={scored.map((s) => xy(at(s.i, s.score, count))).join(' ')}
          className="fill-accent-fg/15"
        />
      )}
      {edges(axes.map((a) => a.score)).map((edge) => {
        const [x1, y1] = at(edge.from, axes[edge.from]!.score!, count)
        const [x2, y2] = at(edge.to, axes[edge.to]!.score!, count)
        return (
          <line
            key={edge.from}
            data-edge={edge.gap ? 'gap' : 'solid'}
            x1={x1}
            y1={y1}
            x2={x2}
            y2={y2}
            strokeWidth={2}
            strokeLinecap="round"
            strokeDasharray={edge.gap ? '2 5' : undefined}
            className="stroke-accent-fg"
          />
        )
      })}
      {scored.map((s) => {
        const [x, y] = at(s.i, s.score, count)
        const axis = axes[s.i]!
        return (
          <g key={axis.key}>
            <circle
              data-vertex={axis.key}
              cx={x}
              cy={y}
              r={4}
              strokeWidth={2}
              className="fill-accent-fg stroke-panel"
            />
            {/* A wider target than the dot, for the pointer's tooltip. */}
            <circle cx={x} cy={y} r={12} fill="transparent">
              <title>{`${axis.label} : ${value(axis)}, ${axis.basis}`}</title>
            </circle>
          </g>
        )
      })}
      {axes.map((a, i) => {
        const [ux, uy] = vertex(i, 100, count)
        const x = CX + (R + LABEL) * ux
        const y = CY + (R + LABEL) * uy
        // Which side of the centre the axis points to: -1, 0 or 1 each way.
        const [sx, sy] = [Math.sign(Math.round(ux)), Math.sign(Math.round(uy))]
        // Above the top half, under the bottom half, level on the sides.
        const top = y + [-14, -2, 10][sy + 1]!
        const anchor = (['end', 'middle', 'start'] as const)[sx + 1]
        return (
          <text key={a.key} data-label={a.key} textAnchor={anchor} className="text-xs">
            <tspan x={x} y={top} className="fill-fg font-medium">
              {a.label}
            </tspan>
            <tspan x={x} y={top + 13} className="fill-muted">
              {a.score ?? 'non noté'}
            </tspan>
          </text>
        )
      })}
    </svg>
  )
}

import { useRef, useState } from 'react'
import { useTrackFavorite } from '../../api/account'
import type { Favorite, FavoriteStage } from '../../api/client'
import { Select } from '../../components/Select'
import { refusal, STAGES } from '../../lib/tracking'

/** Space opens the list, as Alt with an arrow does; the other keys step through the closed one. */
const opens = (e: { key: string; altKey: boolean }) =>
  e.key === ' ' || e.key === 'Enter' || e.altKey

/**
 * Where a favourite stands: a native list, so one gesture on a phone and the
 * keys one expects. Where an arrow changes the closed list's value (browsers that
 * keep their own list, `components/Select`), the choice is saved on Enter or when
 * the field is left, not at every step.
 */
export function StageSelect({
  favorite,
  name,
  bare = false,
}: {
  favorite: Favorite
  /** The ad, for whoever hears the field out of its card. */
  name: string
  /** Without its label, where a table's own line says it. */
  bare?: boolean
}) {
  const track = useTrackFavorite(favorite.id)
  const [chosen, setChosen] = useState<FavoriteStage | null>(null)
  const stepping = useRef(false)

  function save(stage: FavoriteStage | null) {
    // Already on its way: choosing saves, and leaving the field looks again.
    const sent = track.isPending ? track.variables.stage : favorite.stage
    if (stage === null || stage === sent) return
    // Refused, the field goes back to the stage the server still has.
    track.mutate({ stage }, { onSettled: () => setChosen(null) })
  }

  return (
    <div className="text-sm">
      <label className="flex items-center gap-2">
        {!bare && <span className="text-muted">Étape</span>}
        <Select
          value={chosen ?? favorite.stage}
          aria-label={`Étape : ${name}`}
          onPointerDown={() => (stepping.current = false)}
          onKeyDown={(e) => {
            stepping.current = !opens(e)
            if (e.key === 'Enter') save(chosen)
          }}
          onChange={(e) => {
            const stage = e.target.value as FavoriteStage
            setChosen(stage)
            if (!stepping.current) save(stage)
          }}
          onBlur={() => save(chosen)}
          className="min-h-9 max-w-full rounded-md border border-line bg-bg px-2 py-1 font-medium"
        >
          {STAGES.map(([stage, label]) => (
            <option key={stage} value={stage}>
              {label}
            </option>
          ))}
        </Select>
      </label>
      {track.isError && (
        <p role="alert" className="mt-1 text-xs text-accent-fg">
          Étape non enregistrée : {refusal(track.error)}
        </p>
      )}
      <span role="status" className="sr-only">
        {track.isSuccess && 'Étape enregistrée'}
      </span>
    </div>
  )
}

import { useState } from 'react'
import { useSaveSearch, WATCH_EVERY } from '../../api/account'
import type { SavedSearch } from '../../api/client'
import { Modal } from '../../components/Modal'
import { Select } from '../../components/Select'

interface Props {
  query: string
  suggestedName: string
  onClose: () => void
}

/**
 * « Sauvegarder » — names the current search; it then appears under « Recherches ».
 * Ticking « Veille IA » has the worker rerun it at the chosen rhythm and notify
 * only the best new ads and price drops it finds.
 */
export function SaveSearchDialog({ query, suggestedName, onClose }: Props) {
  const save = useSaveSearch()
  const [name, setName] = useState(suggestedName.slice(0, 120))
  const [watch, setWatch] = useState(false)
  const [news, setNews] = useState(true)
  const [drops, setDrops] = useState(true)
  const [every, setEvery] = useState<SavedSearch['watch_every_h']>(24)
  const nothingWatched = watch && !news && !drops
  return (
    <Modal title="Sauvegarder la recherche" onClose={onClose}>
      <form
        className="space-y-3 text-sm"
        onSubmit={(e) => {
          e.preventDefault()
          save.mutate(
            {
              name: name.trim() || suggestedName,
              query,
              // Unticked, the search is only saved: no alert, no veille.
              watch,
              alert_new: watch && news,
              alert_price_drop: watch && drops,
              alert_email: false,
              watch_every_h: every,
            },
            { onSuccess: onClose },
          )
        }}
      >
        <label className="block">
          <span className="text-muted">Nom</span>
          <input
            required
            maxLength={120}
            value={name}
            onChange={(e) => setName(e.target.value)}
            className="mt-1 w-full rounded-md border border-line bg-bg px-2.5 py-1.5"
          />
        </label>
        <fieldset className="space-y-2 rounded-md border border-line px-3 py-2.5">
          <label className="flex items-center gap-2 font-medium">
            <input type="checkbox" checked={watch} onChange={(e) => setWatch(e.target.checked)} />
            Veille IA
          </label>
          <p className="text-xs text-muted">
            La recherche est relancée sur leboncoin au rythme choisi ; l’IA classe ce qu’elle trouve
            (décote DVF, rendement, risques) et vous notifie les 3 biens les plus intéressants.
          </p>
          {watch && (
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2 pl-6">
              <label className="flex items-center gap-1.5">
                <input type="checkbox" checked={news} onChange={(e) => setNews(e.target.checked)} />
                Nouveautés
              </label>
              <label className="flex items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={drops}
                  onChange={(e) => setDrops(e.target.checked)}
                />
                Baisses de prix
              </label>
              <label className="flex items-center gap-1.5">
                <span className="text-muted">Fréquence</span>
                <Select
                  value={every}
                  onChange={(e) => setEvery(Number(e.target.value) as typeof every)}
                  className="rounded-md border border-line bg-bg px-2 py-1"
                >
                  {WATCH_EVERY.map(([hours, label]) => (
                    <option key={hours} value={hours}>
                      {label}
                    </option>
                  ))}
                </Select>
              </label>
            </div>
          )}
          {nothingWatched && (
            <p className="text-xs text-accent-fg">
              Cochez les nouveautés, les baisses de prix ou les deux.
            </p>
          )}
        </fieldset>
        {save.isError && (
          <p role="alert" className="text-accent-fg">
            {save.error.message}
          </p>
        )}
        <button
          type="submit"
          disabled={save.isPending || nothingWatched}
          className="rounded-md bg-accent-strong px-3 py-2 font-medium text-white hover:bg-accent-hover disabled:opacity-60"
        >
          Enregistrer
        </button>
      </form>
    </Modal>
  )
}

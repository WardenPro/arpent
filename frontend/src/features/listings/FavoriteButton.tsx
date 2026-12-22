import { useQueryClient } from '@tanstack/react-query'
import { Heart } from 'lucide-react'
import { useState } from 'react'
import { trackingKey, useFavorites, useToggleFavorite } from '../../api/account'
import type { ListingCard } from '../../api/client'
import { Modal } from '../../components/Modal'
import { hasTracking } from '../../lib/tracking'

/** The heart. Taking it off a favourite one wrote on asks first: the words go with it. */
export function FavoriteButton({
  card,
  className = '',
}: {
  card: ListingCard
  className?: string
}) {
  const client = useQueryClient()
  const favorites = useFavorites()
  const toggle = useToggleFavorite()
  const [asking, setAsking] = useState(false)
  const favorite = favorites.data?.find((f) => f.id === card.id)
  const on = favorite !== undefined

  function press() {
    // A note typed a second ago may still be on its way to the server.
    const saving = client.isMutating({ mutationKey: trackingKey(card.id) }) > 0
    if (on && (saving || hasTracking(favorite))) setAsking(true)
    else toggle.mutate({ card, on: !on })
  }

  return (
    <>
      <button
        type="button"
        aria-pressed={on}
        aria-label={on ? 'Retirer des favoris' : 'Ajouter aux favoris'}
        onClick={press}
        // Stryker disable next-line StringLiteral: the look only, no behaviour hangs on it
        className={`rounded-full bg-black/45 p-1.5 text-white backdrop-blur hover:bg-black/65 ${className}`}
      >
        <Heart size={16} className={on ? 'fill-accent text-accent' : undefined} />
      </button>
      {asking && (
        <Modal title="Retirer ce favori ?" onClose={() => setAsking(false)}>
          <p className="text-sm">
            Votre suivi de ce bien (note, date de visite, offre) sera supprimé avec lui, sans retour
            possible. Pour le garder, passez-le plutôt à l’étape « Écarté ».
          </p>
          <div className="mt-4 flex flex-wrap justify-end gap-2 text-sm">
            <button
              type="button"
              onClick={() => setAsking(false)}
              className="rounded-md border border-line px-3 py-2 hover:bg-panel-hover"
            >
              Garder
            </button>
            <button
              type="button"
              onClick={() => {
                setAsking(false)
                toggle.mutate({ card, on: false })
              }}
              className="rounded-md bg-accent-strong px-3 py-2 font-medium text-white hover:bg-accent-hover"
            >
              Retirer et supprimer
            </button>
          </div>
        </Modal>
      )}
    </>
  )
}

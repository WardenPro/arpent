import { Heart } from 'lucide-react'
import { useFavorites, useToggleFavorite } from '../../api/account'
import type { ListingCard } from '../../api/client'

export function FavoriteButton({
  card,
  className = '',
}: {
  card: ListingCard
  className?: string
}) {
  const favorites = useFavorites()
  const toggle = useToggleFavorite()
  const on = favorites.data?.some((f) => f.id === card.id) ?? false
  return (
    <button
      type="button"
      aria-pressed={on}
      aria-label={on ? 'Retirer des favoris' : 'Ajouter aux favoris'}
      onClick={() => toggle.mutate({ card, on: !on })}
      className={`rounded-full bg-black/45 p-1.5 text-white backdrop-blur hover:bg-black/65 ${className}`}
    >
      <Heart size={16} className={on ? 'fill-accent text-accent' : ''} />
    </button>
  )
}

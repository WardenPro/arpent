import { Bell, Bot, FileText, Home, Map, Newspaper, Tag, type LucideIcon } from 'lucide-react'

export function listingsUrl(query: string): string {
  return query ? `/annonces?${query}` : '/annonces'
}

export interface NavItem {
  to: string
  label: string
  icon: LucideIcon
  /** The lot of docs/PLAN-WEB.md that delivers the page. */
  lot: number
}

/** "Explorer" block of the sidebar, in the order of the reference capture. */
export const EXPLORER: NavItem[] = [
  { to: '/', label: 'Accueil', icon: Home, lot: 10 },
  { to: '/documents', label: 'Documents', icon: FileText, lot: 8 },
  { to: '/annonces', label: 'Annonces', icon: Newspaper, lot: 2 },
  { to: '/carte', label: 'Carte', icon: Map, lot: 6 },
  { to: '/agents', label: 'Agents', icon: Bot, lot: 7 },
]

/** Every favourite and where it stands; opened from the « Favoris » lists rather than from « Explorer ». */
export const FAVORITES_PAGE = '/favoris'

export const NOTIFICATIONS: NavItem = {
  to: '/notifications',
  label: 'Notifications',
  icon: Bell,
  lot: 9,
}

export const PRICING: NavItem = { to: '/tarifs', label: 'Tarifs', icon: Tag, lot: 10 }

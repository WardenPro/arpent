import type { SavedSearch } from '../../api/client'
import type { Coverage } from '../../api/map'
import { cityName } from '../map/links'
import { formatCount, formatDay } from '../../lib/format'
import { filtersFromParams } from '../../lib/searchParams'

const HOUR = 3600
const DAY = 24 * HOUR

export const STATUS: Record<Coverage['status'], string> = {
  followed: 'Ville bien suivie',
  partial: 'Ville suivie en partie',
  none: 'Ville pas encore suivie',
}

const MISSING: Record<Coverage['missing'][number], string> = {
  full_read:
    'La ville n’a pas été lue en entier depuis 30 jours : des annonces peuvent manquer ici.',
  fresh: 'Rien n’y a été lu depuis 48 heures : les dernières annonces peuvent manquer.',
}

/** What stands between the town and « bien suivie », one sentence each. */
export function missingLines({ status, missing }: Coverage): string[] {
  return status === 'none'
    ? ['Arpent n’y a lu aucune annonce récente. Une liste vide ne veut pas dire « rien à vendre ».']
    : missing.map((m) => MISSING[m])
}

/** « il y a 3 h », « il y a 2 jours »: rounded down, never fresher than it is. */
export function ago(epochSeconds: number, now = Date.now() / 1000): string {
  const s = Math.max(0, now - epochSeconds)
  if (s < HOUR) return 'il y a moins d’une heure'
  if (s < 2 * DAY) return `il y a ${Math.floor(s / HOUR)} h`
  return `il y a ${Math.floor(s / DAY)} jours`
}

/** « 4 h », « 40 min », « 3 jours »: how long an ad is online before Arpent sees it. */
export function delay(hours: number): string {
  if (hours < 1) return 'moins d’une heure'
  if (hours < 48) return `${Math.round(hours)} h`
  return `${Math.round(hours / 24)} jours`
}

const AREAS = {
  department: (v: string) => `tout le département ${v}`,
  zipcode: (v: string) => `tout le code postal ${v}`,
  city: () => 'toute la ville',
}

/** « 12 déc., toute la ville : 57 annonces ». */
export function fullReadLine(read: NonNullable<Coverage['full_read']>): string {
  const where = `${formatDay(read.at)}, ${AREAS[read.area](read.area_value)}`
  return read.announced == null
    ? where
    : `${where} : ${formatCount(read.announced, 'annonce', 'annonces')}`
}

/** The search « Suivre cette ville » saves: every ad of the town, nothing else. */
export function followQuery(name: string, kind: Coverage['kind']): string {
  const params = new URLSearchParams({ city: cityName(name) })
  if (kind === 'for_rent') params.set('kind', kind)
  return params.toString()
}

/** Does this saved search already tell of every new ad of the town? */
export function follows(search: SavedSearch, name: string, kind: Coverage['kind']): boolean {
  const wanted = filtersFromParams(new URLSearchParams(search.query))
  const narrowed = Object.keys(wanted).some((key) => !['city', 'kind', 'sort'].includes(key))
  return (
    search.alert_new &&
    !narrowed &&
    (wanted.kind ?? 'for_sale') === kind &&
    wanted.city?.toLowerCase() === cityName(name).toLowerCase()
  )
}

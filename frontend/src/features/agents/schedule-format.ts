import type { Run, Schedule } from '../../api/client'

/** ISO weekdays, as the server stores them: 1 = lundi … 7 = dimanche. */
export const WEEKDAYS: { iso: number; label: string }[] = [
  { iso: 1, label: 'Lundi' },
  { iso: 2, label: 'Mardi' },
  { iso: 3, label: 'Mercredi' },
  { iso: 4, label: 'Jeudi' },
  { iso: 5, label: 'Vendredi' },
  { iso: 6, label: 'Samedi' },
  { iso: 7, label: 'Dimanche' },
]

/** The zones offered; the server accepts any IANA name, these are the usual ones. */
export const ZONES = ['Europe/Paris', 'Europe/Brussels', 'Europe/London', 'UTC']

export const RUN_STATUS: Record<string, string> = {
  queued: 'en attente',
  running: 'en cours',
  done: 'réponse prête',
  error: 'échec',
  stopped: 'arrêté',
}

const USD = new Intl.NumberFormat('fr-FR', {
  style: 'currency',
  currency: 'USD',
  maximumFractionDigits: 3,
})

/** « Lundi, mercredi à 08:00 (Europe/Paris) » — or « Tous les jours … ». */
export function rhythmOf(s: Pick<Schedule, 'days' | 'time' | 'tz'>): string {
  const names = s.days.map((d) => WEEKDAYS[d - 1]?.label ?? '')
  const list = names.length === 7 ? 'tous les jours' : names.map((n) => n.toLowerCase()).join(', ')
  const text = `${list} à ${s.time} (${s.tz})`
  return text.charAt(0).toUpperCase() + text.slice(1)
}

/** A moment, read in the schedule's own zone: « lundi 14 décembre, 08:00 ». */
export function whenOf(epochSeconds: number, tz: string): string {
  return new Date(epochSeconds * 1000).toLocaleString('fr-FR', {
    weekday: 'long',
    day: 'numeric',
    month: 'long',
    hour: '2-digit',
    minute: '2-digit',
    timeZone: tz,
  })
}

export function costOf(run: Pick<Run, 'cost_usd'>): string {
  return run.cost_usd == null ? '—' : USD.format(run.cost_usd)
}

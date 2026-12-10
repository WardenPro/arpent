/** Shared wording and colours of the map's two panels. */

const whole = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 0 })
const oneDecimal = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 1 })
const monthYear = new Intl.DateTimeFormat('fr-FR', { month: 'long', year: 'numeric' })
const dayMonthYear = new Intl.DateTimeFormat('fr-FR', {
  day: 'numeric',
  month: 'long',
  year: 'numeric',
})

export const NOT_GIVEN = 'non renseigné'

/** The four zone colours: the reference first (the app's orange). */
export const ZONE_COLORS = ['#f0612d', '#2a9d8f', '#8b7cf6', '#e2b93b']

/** The official DPE label colours, A to G. */
export const DPE_COLORS: Record<string, string> = {
  A: '#009036',
  B: '#53af31',
  C: '#c6d300',
  D: '#fdea14',
  E: '#fbba00',
  F: '#eb6909',
  G: '#e30613',
}
export const DPE_LETTERS = ['A', 'B', 'C', 'D', 'E', 'F', 'G'] as const
/** Dark text on the light labels (C, D, E), white on the others. */
export const DPE_TEXT: Record<string, string> = {
  A: '#ffffff',
  B: '#ffffff',
  C: '#1a1a1a',
  D: '#1a1a1a',
  E: '#1a1a1a',
  F: '#ffffff',
  G: '#ffffff',
}

export function count(n: number): string {
  return whole.format(n)
}

export function ppsqm(v: number | null | undefined): string {
  return v == null ? '—' : `${whole.format(v)} €/m²`
}

export function euros(v: number | null | undefined): string {
  return v == null ? '—' : `${whole.format(v)} €`
}

export function surface(v: number | null | undefined): string {
  return v == null ? '—' : `${oneDecimal.format(v)} m²`
}

/** « −12 % », « +3,5 % »: a real minus sign, and a plus for a rise. */
export function signedPct(v: number | null | undefined): string {
  if (v == null) return '—'
  const abs = oneDecimal.format(Math.abs(v))
  if (v > 0) return `+${abs} %`
  return v < 0 ? `−${abs} %` : `${abs} %`
}

export function pct(v: number | null | undefined): string {
  return v == null ? '—' : `${oneDecimal.format(v)} %`
}

/** ISO date → « août 2025 ». */
export function monthOf(iso: string | null | undefined): string {
  const d = parseIso(iso)
  return d ? monthYear.format(d) : ''
}

/** ISO date → « 20 août 2025 ». */
export function dayOf(iso: string | null | undefined): string {
  const d = parseIso(iso)
  return d ? dayMonthYear.format(d) : (iso ?? '')
}

function parseIso(iso: string | null | undefined): Date | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso ?? '')
  return m ? new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3])) : null
}

/** « 1 vente », « 4 ventes ». */
export function plural(n: number, one: string, many: string): string {
  return `${count(n)} ${n > 1 ? many : one}`
}

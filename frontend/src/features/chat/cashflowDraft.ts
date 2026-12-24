import type { CashflowFigures, CashflowInputs, CashflowLotFigures } from '../../api/chats'
import { fromChoice, toChoice, type FurnishedChoice } from '../../lib/furnished'

/** The fields of the cash-flow card's « Modifier » form (`CashflowEditor`). */
type Name = keyof CashflowFigures
export type Choice = 'tax_regime' | 'tax_bracket_pct' | 'property_type' | 'insee'
type Flag = 'new_build' | 'works_financed' | 'furnished'
export type Amount = Exclude<Name, Choice | Flag | 'lots'>

export interface Field {
  name: Amount
  label: string
  unit: string
  step: number
}

/** What one changes first; the rest waits under « Autres réglages ». */
export const FIRST: Field[] = [
  { name: 'price', label: 'Prix', unit: '€', step: 1000 },
  { name: 'rent_monthly', label: 'Loyer', unit: '€/mois', step: 10 },
  { name: 'works_cost', label: 'Travaux à l’achat', unit: '€', step: 1000 },
  { name: 'down_payment', label: 'Apport', unit: '€', step: 1000 },
]
export const PROPERTY: Field[] = [
  { name: 'rent_charges_monthly', label: 'Dont charges comprises', unit: '€/mois', step: 5 },
  { name: 'furnished_premium_pct', label: 'Prime du meublé', unit: '%', step: 0.5 },
  { name: 'units', label: 'Logements (immeuble entier)', unit: '', step: 1 },
  { name: 'surface', label: 'Surface habitable', unit: 'm²', step: 1 },
]
/** Taken from the lots when the property is let by lots: not asked then. */
export const FROM_LOTS: Amount[] = ['rent_monthly', 'rent_charges_monthly']
export const COSTS: Field[] = [
  { name: 'property_tax_annual', label: 'Taxe foncière', unit: '€/an', step: 50 },
  { name: 'co_ownership_annual', label: 'Copropriété non récupérable', unit: '€/an', step: 50 },
  { name: 'insurance_annual', label: 'Assurance', unit: '€/an', step: 10 },
  { name: 'maintenance_pct', label: 'Entretien', unit: '% des loyers', step: 0.5 },
  { name: 'management_pct', label: 'Gestion', unit: '% des loyers', step: 0.5 },
  { name: 'vacancy_months', label: 'Vacance', unit: 'mois par an', step: 0.5 },
  { name: 'unpaid_pct', label: 'Impayés', unit: '% des loyers', step: 0.5 },
  { name: 'furniture_cost', label: 'Mobilier (meublé)', unit: '€', step: 500 },
]
export const LOAN: Field[] = [
  { name: 'monthly_payment', label: 'Mensualité du crédit', unit: '€/mois', step: 10 },
  { name: 'years', label: 'Durée', unit: 'ans', step: 1 },
  { name: 'rate_pct', label: 'Taux', unit: '% par an', step: 0.05 },
]
const AMOUNTS = [...FIRST, ...PROPERTY, ...COSTS, ...LOAN].map((f) => f.name)
const CHOICES: Choice[] = ['tax_regime', 'tax_bracket_pct', 'property_type', 'insee']

export const REGIMES: [string, string][] = [
  ['micro_foncier', 'Location nue, micro-foncier'],
  ['reel', 'Location nue, réel'],
  ['lmnp_micro', 'Meublé LMNP, micro-BIC'],
  ['lmnp_reel', 'Meublé LMNP, réel'],
]
export const BRACKETS = [0, 11, 30, 41, 45]
export const KINDS: [string, string][] = [
  ['apartment', 'Appartement'],
  ['house', 'Maison'],
  ['building', 'Immeuble'],
]
export const LOT_KINDS: [CashflowLotFigures['kind'], string][] = [
  ['logement', 'Logement'],
  ['garage', 'Garage'],
  ['local', 'Local'],
  ['autre', 'Autre'],
]
const INSEE = /^[0-9][0-9AB][0-9]{3}$/

/** A lot as typed: its rent and charges hors charges, in euros a month. */
export interface DraftLot {
  kind: CashflowLotFigures['kind']
  label: string
  rent_monthly: string
  charges_monthly: string
}

/** What the person typed, as typed: an empty field leaves the calculator's default. */
export type Draft = Record<Amount | Choice, string> & {
  new_build: boolean
  works_financed: boolean
  /** The state the rent stands for; '' when unknown. */
  furnished: FurnishedChoice
  /** The lots of a property let by lots; `null` for a single rent. */
  lots: DraftLot[] | null
}

export const text = (v: unknown): string =>
  typeof v === 'number' || typeof v === 'string' ? String(v) : ''

/** A lot's fields: those not given stay empty. */
const lotDraft = (lot: Partial<CashflowLotFigures> & Pick<CashflowLotFigures, 'kind'>) => ({
  kind: lot.kind,
  label: text(lot.label),
  rent_monthly: text(lot.rent_monthly),
  charges_monthly: text(lot.charges_monthly),
})

export const NEW_LOT: DraftLot = lotDraft({ kind: 'logement' })

/** The form's fields for these figures: those not given stay empty. */
export function draftOf(figures: Partial<CashflowInputs>): Draft {
  const draft = {
    new_build: figures.new_build === true,
    works_financed: figures.works_financed !== false,
    furnished: toChoice(figures.furnished),
    lots: figures.lots?.map(lotDraft) ?? null,
  } as Draft
  for (const name of [...AMOUNTS, ...CHOICES]) {
    draft[name] = text(figures[name])
  }
  return draft
}

export const PROBLEMS = {
  amounts: 'Prix et loyer : des montants positifs, en euros.',
  lots: 'Chaque lot : un loyer positif, en euros.',
  premium: 'Prime du meublé : un pourcentage de 0 à 100.',
  insee: 'Code INSEE : cinq caractères, comme 68224 ou 2A004.',
}
export type Problem = keyof typeof PROBLEMS

const positive = (v: string) => Number(v) > 0

/** Why the draft cannot be computed yet, or `null`. */
export function problemOf(draft: Draft): Problem | null {
  if (!positive(draft.price) || (!draft.lots && !positive(draft.rent_monthly))) return 'amounts'
  if (draft.lots && (!draft.lots.length || !draft.lots.every((l) => positive(l.rent_monthly)))) {
    return 'lots'
  }
  const premium = Number(draft.furnished_premium_pct)
  if (premium < 0 || premium > 100) return 'premium'
  if (draft.insee.trim() && !INSEE.test(draft.insee.trim())) return 'insee'
  return null
}

/** The figures a draft stands for; `null` while one is missing or wrong (`problemOf`). */
export function figuresOf(draft: Draft): CashflowFigures | null {
  if (problemOf(draft)) return null
  const out: Record<string, unknown> = {}
  for (const name of AMOUNTS) {
    // A number field holds a figure or nothing: the browser keeps the rest out.
    if (draft[name] !== '' && !(draft.lots && FROM_LOTS.includes(name))) {
      out[name] = Number(draft[name])
    }
  }
  if (draft.lots) out.lots = draft.lots.map(lotOf)
  if (draft.tax_regime) out.tax_regime = draft.tax_regime
  if (draft.tax_bracket_pct) out.tax_bracket_pct = Number(draft.tax_bracket_pct)
  if (draft.property_type) out.property_type = draft.property_type
  if (draft.insee.trim()) out.insee = draft.insee.trim()
  const furnished = fromChoice(draft.furnished)
  if (furnished !== undefined) out.furnished = furnished
  if (draft.new_build) out.new_build = true
  if (!draft.works_financed) out.works_financed = false
  return out as CashflowFigures
}

/** A lot as the API takes it: no source, the server says where its rent comes from. */
function lotOf(lot: DraftLot): CashflowLotFigures {
  const out: CashflowLotFigures = { kind: lot.kind, rent_monthly: Number(lot.rent_monthly) }
  const label = lot.label.trim().slice(0, 60)
  if (label) out.label = label
  if (lot.charges_monthly !== '') out.charges_monthly = Number(lot.charges_monthly)
  return out
}

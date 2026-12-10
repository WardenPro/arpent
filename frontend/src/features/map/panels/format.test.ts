import { describe, expect, it } from 'vitest'
import { dayOf, euros, monthOf, pct, plural, ppsqm, signedPct, surface } from './format'

const nb = (s: string) => s.replace(/\s/g, ' ')

describe('panel formats', () => {
  it('prices and surfaces, a dash when unknown', () => {
    expect(nb(ppsqm(4975))).toBe('4 975 €/m²')
    expect(nb(euros(117000))).toBe('117 000 €')
    expect(surface(25.25)).toBe('25,3 m²')
    for (const f of [ppsqm, euros, surface, pct, signedPct]) expect(f(null)).toBe('—')
  })

  it('a real minus sign, a plus for a rise', () => {
    expect(signedPct(-12)).toBe('−12 %')
    expect(signedPct(3.46)).toBe('+3,5 %')
    expect(signedPct(0)).toBe('0 %')
    expect(pct(6.3)).toBe('6,3 %')
  })

  it('dates in French, whatever the time zone', () => {
    expect(monthOf('2025-08-01')).toBe('août 2025')
    expect(dayOf('2025-08-20')).toBe('20 août 2025')
    expect(monthOf(null)).toBe('')
    expect(dayOf('bientôt')).toBe('bientôt')
    expect(dayOf(undefined)).toBe('')
  })

  it('plurals', () => {
    expect(plural(1, 'vente', 'ventes')).toBe('1 vente')
    expect(nb(plural(1200, 'vente', 'ventes'))).toBe('1 200 ventes')
    expect(plural(0, 'vente', 'ventes')).toBe('0 vente')
  })
})

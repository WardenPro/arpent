import { describe, expect, it } from 'vitest'
import { costOf, rhythmOf, whenOf } from './schedule-format'

describe('schedule-format', () => {
  it('names the weekdays, or says every day', () => {
    expect(rhythmOf({ days: [1], time: '08:00', tz: 'Europe/Paris' })).toBe(
      'Lundi à 08:00 (Europe/Paris)',
    )
    expect(rhythmOf({ days: [2, 4, 6], time: '18:30', tz: 'UTC' })).toBe(
      'Mardi, jeudi, samedi à 18:30 (UTC)',
    )
    expect(rhythmOf({ days: [1, 2, 3, 4, 5, 6, 7], time: '07:00', tz: 'UTC' })).toBe(
      'Tous les jours à 07:00 (UTC)',
    )
  })

  it('reads a moment in the schedule’s own zone', () => {
    // 1 800 000 000 s = vendredi 15 janvier 2027, 08:00 UTC : 09:00 à Paris (UTC+1).
    expect(whenOf(1_800_000_000, 'Europe/Paris')).toBe('vendredi 15 janvier à 09:00')
    expect(whenOf(1_800_000_000, 'UTC')).toBe('vendredi 15 janvier à 08:00')
  })

  it('shows a dollar cost, or a dash while the run has made no call', () => {
    expect(costOf({ cost_usd: 0.0421 })).toContain('0,042')
    expect(costOf({ cost_usd: null })).toBe('—')
  })
})

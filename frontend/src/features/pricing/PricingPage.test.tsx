import { screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { holdReplies, MONTH, renderPage, stubApi } from '../../test/utils'
import { PricingPage } from './PricingPage'

describe('PricingPage', () => {
  it('says what is free and shows the month', async () => {
    stubApi({ 'GET /api/v1/me/month': () => ({ body: { ...MONTH, limit_tokens: 0 } }) })
    renderPage(<PricingPage />)
    expect(screen.getByRole('heading', { name: 'Tarifs' })).toBeInTheDocument()
    expect(screen.getByText(/rien à payer/)).toBeInTheDocument()
    const free = screen.getByRole('region', { name: 'Hors quota' })
    expect(free).toHaveTextContent('Vos documents (PDF) : jusqu’à 100, de 10 Mo au plus chacun')
    expect(within(free).getByRole('link', { name: /^Vos documents/ })).toHaveAttribute(
      'href',
      '/documents',
    )
    // True for a member and for an admin, whose assistant may search live.
    expect(
      screen.getByText(/seul un compte administrateur peut lui faire lancer une recherche payante/),
    ).toBeInTheDocument()
    const month = await screen.findByRole('region', { name: 'Votre mois' })
    expect(month).toHaveTextContent('10 %')
    expect(month).toHaveTextContent('0,50 $US sur 5,00 $US')
    expect(month).toHaveTextContent('12 000 (pas de limite)')
    expect(month).toHaveTextContent('le 1 janvier')
  })

  it('keeps a placeholder for the month while it loads', async () => {
    const hold = holdReplies()
    stubApi({ 'GET /api/v1/me/month': hold.reply(MONTH) })
    renderPage(<PricingPage />)
    expect(screen.getByRole('status', { name: 'Chargement de votre mois…' })).toHaveAttribute(
      'aria-busy',
      'true',
    )

    hold.release()
    expect(await screen.findByRole('region', { name: 'Votre mois' })).toHaveTextContent('10 %')
    expect(
      screen.queryByRole('status', { name: 'Chargement de votre mois…' }),
    ).not.toBeInTheDocument()
  })
})

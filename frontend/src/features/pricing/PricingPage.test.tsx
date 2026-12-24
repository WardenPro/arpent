import { screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { FREE_ME, freeMonth, holdReplies, ME, MONTH, renderPage, stubApi } from '../../test/utils'
import { PricingPage } from './PricingPage'

describe('PricingPage', () => {
  const items = (name: string) =>
    within(screen.getByRole('region', { name }))
      .getAllByRole('link')
      .map((a) => [a.getAttribute('href'), a.textContent])

  it('says what is free, what the subscription adds, and how the questions count', async () => {
    stubApi()
    renderPage(<PricingPage plan={ME.plan} />)
    expect(screen.getByRole('heading', { name: 'Tarifs' })).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Gratuit' })).toHaveTextContent('0 €')
    expect(items('Gratuit')).toEqual([
      ['/annonces', 'Les annonces relevées, la carte des prix, les fiches et leur écart au marché'],
      ['/carte', 'La preuve que votre ville est suivie : ventes notariées, loyers, annonces'],
      [
        '/notifications',
        'Favoris, recherches sauvegardées, alertes de nouveautés et de baisses de prix',
      ],
      ['/chat', '3 questions aux agents experts, offertes une seule fois'],
      ['/annonces', 'Le prix d’offre conseillé d’un bien, celui de votre choix'],
    ])
    expect(screen.getByRole('region', { name: 'Abonné' })).toHaveTextContent('5 € par mois')
    expect(items('Abonné')).toEqual([
      [
        '/agents',
        '30 questions par mois aux agents experts : budget, investissement, foncier, compromis',
      ],
      ['/chat', 'Le cash-flow d’un bien refait avec vos chiffres : apport, taux, loyer, charges'],
      ['/annonces', 'Le prix d’offre conseillé de tous les biens'],
      [
        '/documents',
        'Vos documents lus par l’assistant : jusqu’à 100, de 10\u00a0Mo au plus chacun',
      ],
      ['/agents', 'Les planifications : une question reposée à date fixe'],
      ['/notifications', 'La veille IA : votre recherche relancée, et les 3 biens à regarder'],
    ])
    expect(screen.getByText(/ont donc aussi un plafond par mois/)).toBeInTheDocument()
    // True for a member and for an admin, whose assistant may search live.
    expect(
      screen.getByText(/seul un compte administrateur peut lui faire lancer une recherche payante/),
    ).toBeInTheDocument()
  })

  it('shows a subscriber their month', async () => {
    stubApi({ 'GET /api/v1/me/month': () => ({ body: { ...MONTH, limit_tokens: 0 } }) })
    renderPage(<PricingPage plan={ME.plan} />)
    const month = await screen.findByRole('region', { name: 'Votre mois' })
    expect(month).toHaveTextContent('10 %')
    expect(month).toHaveTextContent('Questions3 sur 30')
    expect(month).toHaveTextContent('0,50 $US sur 5,00 $US')
    expect(month).toHaveTextContent('12 000 (pas de limite)')
    expect(month).toHaveTextContent('le 1 janvier')
    expect(screen.getByRole('region', { name: 'Abonné' })).toHaveTextContent('Votre compte')
    expect(screen.getByRole('region', { name: 'Gratuit' })).not.toHaveTextContent('Votre compte')
    expect(screen.queryByRole('heading', { name: 'Comment s’abonner' })).toBeNull()
  })

  it('shows a free account its questions, and how to subscribe', async () => {
    stubApi({ 'GET /api/v1/me/month': () => ({ body: freeMonth(1) }) })
    renderPage(<PricingPage plan={FREE_ME.plan} />)
    const given = await screen.findByRole('region', { name: 'Vos questions offertes' })
    expect(given).toHaveTextContent('1 sur 3')
    expect(given).not.toHaveTextContent('Remise à zéro')
    expect(screen.getByRole('region', { name: 'Gratuit' })).toHaveTextContent('Votre compte')
    expect(screen.getByRole('region', { name: 'Abonné' })).not.toHaveTextContent('Votre compte')
    expect(screen.getByRole('region', { name: 'Comment s’abonner' })).toHaveTextContent(
      'un administrateur ouvre l’abonnement sur votre compte',
    )
  })

  it('promises no number of questions where the site sets none', () => {
    stubApi()
    renderPage(<PricingPage plan={{ ...ME.plan, month_questions: 0 }} />)
    expect(screen.getByRole('link', { name: /^Questions sans limite aux agents/ })).toBeVisible()
  })

  it('keeps a placeholder for the month while it loads', async () => {
    const hold = holdReplies()
    stubApi({ 'GET /api/v1/me/month': hold.reply(MONTH) })
    renderPage(<PricingPage plan={ME.plan} />)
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

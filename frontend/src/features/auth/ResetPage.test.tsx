import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { ME, renderPage, stubApi } from '../../test/utils'
import { ResetPage } from './ResetPage'

const PATH = { path: '/reinitialiser/tok', route: '/reinitialiser/:token' }

describe('ResetPage', () => {
  it('sets the new password for the account the link names', async () => {
    let body: unknown
    stubApi({
      'GET /api/v1/auth/reset/tok': () => ({ body: { email: 'lost@exemple.fr', expires_at: 1 } }),
      'POST /api/v1/auth/reset': async (_u, req) => {
        body = await req.json()
        return { body: ME }
      },
    })
    renderPage(<ResetPage />, PATH)
    expect(await screen.findByDisplayValue('lost@exemple.fr')).toHaveAttribute('readonly')
    const password = screen.getByLabelText('Mot de passe (10 caractères minimum)')
    expect(password).toBeRequired()
    expect(password).toHaveAttribute('type', 'password')
    expect(password).toHaveAttribute('autocomplete', 'new-password')
    expect(password).toHaveAttribute('minlength', '10')
    expect(password).toHaveAttribute('maxlength', '256')
    await userEvent.type(password, 'a fresh passphrase')
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer et me connecter' }))
    await expect.poll(() => body).toEqual({ token: 'tok', password: 'a fresh passphrase' })
  })

  it('says a used or expired link is dead', async () => {
    stubApi({
      'GET /api/v1/auth/reset/tok': () => ({ status: 404, body: { detail: 'lien invalide' } }),
    })
    renderPage(<ResetPage />, PATH)
    expect(await screen.findByText('Lien invalide')).toBeInTheDocument()
    expect(screen.queryByRole('button')).toBeNull()
  })
})

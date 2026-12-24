import { render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import { Thinking } from './Thinking'

it('says the page is getting back to the answer instead of how long it takes', () => {
  const { rerender } = render(<Thinking since={Date.now() / 1000 - 72.5} />)
  expect(screen.getByRole('status')).toHaveTextContent('L’agent réfléchit depuis 1 min 1')
  rerender(<Thinking since={0} lost />)
  expect(screen.getByRole('status')).toHaveTextContent(
    /^Connexion perdue, reconnexion en cours\. Une réponse commencée continue sans vous\.$/,
  )
  rerender(<Thinking since={0} queued />)
  expect(screen.getByRole('status')).toHaveTextContent(/^En attente depuis/)
})

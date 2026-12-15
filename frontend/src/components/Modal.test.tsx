import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { Modal } from './Modal'

const FRAME =
  'm-auto w-[calc(100vw-2rem)] rounded-xl border border-line bg-panel p-0 text-fg backdrop:bg-black/50'

describe('Modal', () => {
  it('is a narrow dialog unless asked wide, for a map or a table', () => {
    const { rerender } = render(
      <Modal title="Titre" onClose={() => {}}>
        contenu
      </Modal>,
    )
    const dialog = () => screen.getByRole('dialog', { name: 'Titre', hidden: true })
    expect(dialog()).toHaveProperty('className', `${FRAME} max-w-md`)
    rerender(
      <Modal title="Titre" onClose={() => {}} wide>
        contenu
      </Modal>,
    )
    expect(dialog()).toHaveProperty('className', `${FRAME} max-w-6xl`)
  })
})

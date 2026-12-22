import { render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import { SegButton, Segmented } from './Segmented'

it('sets the pressed button apart from the others', () => {
  render(
    <Segmented label="Vue">
      <SegButton active onClick={() => {}}>
        Une
      </SegButton>
      <SegButton active={false} onClick={() => {}}>
        Autre
      </SegButton>
    </Segmented>,
  )
  const [on, off] = screen.getAllByRole('button')
  expect(on).toHaveClass('rounded', 'bg-panel-hover', 'text-fg')
  expect(on).not.toHaveClass('text-muted')
  expect(off).toHaveClass('rounded', 'text-muted')
  expect(off).not.toHaveClass('bg-panel-hover')
})

import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { Select } from './Select'

it('is a list of the site, with the look its place adds and everything a list takes', async () => {
  const onChange = vi.fn()
  render(
    <Select aria-label="Tri" defaultValue="b" className="text-xs" onChange={onChange}>
      <option value="a">Prix</option>
      <option value="b">Surface</option>
    </Select>,
  )
  const list = screen.getByRole('combobox', { name: 'Tri' })
  expect(list).toHaveClass('dropdown', 'text-xs')
  expect(list).toHaveValue('b')
  await userEvent.selectOptions(list, 'Prix')
  expect(onChange).toHaveBeenCalledTimes(1)
  expect(list).toHaveValue('a')
})

it('needs no class of its own', () => {
  render(<Select aria-label="Tri" />)
  expect(screen.getByRole('combobox')).toHaveAttribute(
    'class',
    expect.stringMatching(/^dropdown ?$/),
  )
})

import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { Chip } from '../../api/client'
import { FilterChips } from './FilterChips'

const CHIPS: Chip[] = [
  { field: 'property_type', label: 'Appartement' },
  { field: 'city', label: 'La Ciotat' },
  { field: 'q', value: 'vue mer', label: 'Vue mer' },
  { field: 'q', value: 'piscine', label: 'Piscine' },
]

describe('FilterChips', () => {
  it('renders nothing without a filter', () => {
    const { container } = render(<FilterChips chips={[]} onRemove={vi.fn()} onClear={vi.fn()} />)
    expect(container).toBeEmptyDOMElement()
    expect(screen.queryByRole('button', { name: 'Tout effacer' })).not.toBeInTheDocument()
  })

  it('one pill per chip, in order, then « Tout effacer »', () => {
    render(<FilterChips chips={CHIPS} onRemove={vi.fn()} onClear={vi.fn()} />)
    const list = screen.getByRole('list', { name: 'Filtres actifs' })
    expect(
      within(list)
        .getAllByRole('listitem')
        .map((li) => li.textContent),
    ).toEqual(['Appartement', 'La Ciotat', 'Vue mer', 'Piscine', 'Tout effacer'])
  })

  it('removes exactly the chip clicked, keyword terms one by one', async () => {
    const onRemove = vi.fn()
    const onClear = vi.fn()
    render(<FilterChips chips={CHIPS} onRemove={onRemove} onClear={onClear} />)
    await userEvent.click(screen.getByRole('button', { name: 'Retirer Piscine' }))
    expect(onRemove).toHaveBeenCalledTimes(1)
    expect(onRemove).toHaveBeenCalledWith(CHIPS[3])
    await userEvent.click(screen.getByRole('button', { name: 'Retirer La Ciotat' }))
    expect(onRemove).toHaveBeenLastCalledWith(CHIPS[1])
    expect(onClear).not.toHaveBeenCalled()
  })

  it('« Tout effacer » clears without removing chip by chip', async () => {
    const onRemove = vi.fn()
    const onClear = vi.fn()
    render(<FilterChips chips={CHIPS} onRemove={onRemove} onClear={onClear} />)
    await userEvent.click(screen.getByRole('button', { name: 'Tout effacer' }))
    expect(onClear).toHaveBeenCalledTimes(1)
    expect(onRemove).not.toHaveBeenCalled()
  })

  it('each remove button is reachable by keyboard', async () => {
    const onRemove = vi.fn()
    render(<FilterChips chips={CHIPS.slice(0, 1)} onRemove={onRemove} onClear={vi.fn()} />)
    await userEvent.tab()
    expect(screen.getByRole('button', { name: 'Retirer Appartement' })).toHaveFocus()
    await userEvent.keyboard('{Enter}')
    expect(onRemove).toHaveBeenCalledWith(CHIPS[0])
  })
})

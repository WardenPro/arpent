import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { placeholderColor } from '../../lib/placeholder'
import { DpeBadge } from './DpeBadge'
import { PhotoMosaic } from './PhotoMosaic'

const urls = (n: number) => Array.from({ length: n }, (_, i) => `https://img.leboncoin.fr/${i}.jpg`)

describe('PhotoMosaic', () => {
  it('shows one large and three small photos with +N, through the proxy', () => {
    const { container } = render(<PhotoMosaic images={urls(7)} title="T3" />)
    const imgs = container.querySelectorAll('img')
    expect(imgs).toHaveLength(4)
    expect(imgs[0]).toHaveAttribute('src', '/api/v1/img?u=https%3A%2F%2Fimg.leboncoin.fr%2F0.jpg')
    expect(imgs[0]).toHaveAttribute('alt', 'T3')
    expect(screen.getByText('+3')).toBeInTheDocument()
  })

  it('handles one photo and none', () => {
    const { container, rerender } = render(<PhotoMosaic images={urls(1)} />)
    expect(container.querySelectorAll('img')).toHaveLength(1)
    rerender(<PhotoMosaic images={[]} />)
    expect(screen.getByRole('img', { name: 'Pas de photo' })).toBeInTheDocument()
  })

  it('shows a stand-in for a photo that fails, and keeps the others', () => {
    const { container } = render(<PhotoMosaic images={urls(2)} title="T3" seed="a1" />)
    fireEvent.error(container.querySelector('img')!)
    expect(screen.getByRole('img', { name: 'T3' })).toBeInTheDocument()
    expect(container.querySelectorAll('img')).toHaveLength(1)
  })

  it('colours each stand-in by the listing and by the photo’s place in it', () => {
    const { container } = render(<PhotoMosaic images={urls(3)} seed="a1" />)
    for (const img of container.querySelectorAll('img')) fireEvent.error(img)
    const tiles = [...container.querySelectorAll<HTMLElement>('[style*="linear-gradient"]')]
    expect(tiles).toHaveLength(3)
    expect(tiles[0]!.style.background).toContain(placeholderColor('a1-0'))
    expect(tiles[1]!.style.background).toContain(placeholderColor('a1-1'))
    expect(tiles[2]!.style.background).toContain(placeholderColor('a1-2'))
  })

  it('colours the DPE and ignores junk', () => {
    const { container, rerender } = render(<DpeBadge value="b" />)
    expect(container.textContent).toBe('DPE B')
    rerender(<DpeBadge value="Z" />)
    expect(container.textContent).toBe('')
  })
})

import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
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
    expect(screen.getByText('Pas de photo')).toBeInTheDocument()
  })

  it('colours the DPE and ignores junk', () => {
    const { container, rerender } = render(<DpeBadge value="b" />)
    expect(container.textContent).toBe('DPE B')
    rerender(<DpeBadge value="Z" />)
    expect(container.textContent).toBe('')
  })
})

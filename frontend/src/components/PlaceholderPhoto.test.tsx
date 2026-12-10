import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { placeholderBackground, placeholderColor } from '../lib/placeholder'
import { PlaceholderPhoto, SafePhoto } from './PlaceholderPhoto'

const seeds = Array.from({ length: 100 }, (_, i) => `annonce-${i}`)

/** The background as the DOM stores it: jsdom drops the `to bottom` keyword. */
function stored(css: string): string {
  const probe = document.createElement('div')
  probe.style.background = css
  return probe.style.background
}

describe('placeholderColor', () => {
  it('gives the same colour for the same seed', () => {
    expect(placeholderColor('a1-0')).toBe(placeholderColor('a1-0'))
  })

  it('gives most seeds a colour of their own', () => {
    expect(new Set(seeds.map(placeholderColor)).size).toBeGreaterThan(95)
  })

  it('is an rgb() triple with every channel between 60 and 255', () => {
    for (const seed of ['', 'a1', 'annonce-42', 'Appartement 3 pièces ✨', ...seeds]) {
      const channels = placeholderColor(seed)
        .match(/^rgb\((\d+), (\d+), (\d+)\)$/)
        ?.slice(1)
      expect(channels, seed).toHaveLength(3)
      for (const c of channels ?? []) {
        expect(Number(c)).toBeGreaterThanOrEqual(60)
        expect(Number(c)).toBeLessThanOrEqual(255)
      }
    }
  })

  it('keeps the colour of the empty seed, so a listing’s stand-in never changes', () => {
    expect(placeholderColor('')).toBe('rgb(81, 180, 210)')
  })
})

describe('placeholderBackground', () => {
  it('fades the seed’s colour to the dark floor, top to bottom', () => {
    expect(placeholderBackground('a1')).toBe(
      `linear-gradient(to bottom, ${placeholderColor('a1')}, rgb(40, 40, 48))`,
    )
  })
})

describe('PlaceholderPhoto', () => {
  it('is named « Pas de photo » by default, and paints its seed’s gradient', () => {
    render(<PlaceholderPhoto seed="a1" />)
    const tile = screen.getByRole('img', { name: 'Pas de photo' })
    expect(tile.style.background).toBe(stored(placeholderBackground('a1')))
  })

  it('takes its own name, or stays out of the accessibility tree when decorative', () => {
    const { container, rerender } = render(<PlaceholderPhoto seed="a1" label="T3" />)
    expect(screen.getByRole('img', { name: 'T3' })).toBeInTheDocument()
    rerender(<PlaceholderPhoto seed="a1" label="" />)
    expect(screen.queryByRole('img')).not.toBeInTheDocument()
    expect(container.firstElementChild).toHaveAttribute('aria-hidden', 'true')
  })
})

describe('SafePhoto', () => {
  it('shows the photo, then a stand-in once it fails', () => {
    const { container } = render(
      <SafePhoto
        src="https://img.test/1.jpg"
        alt="T3"
        seed="a1-0"
        loading="lazy"
        className="h-8"
      />,
    )
    const photo = container.querySelector('img')!
    expect(photo).toHaveAttribute('src', 'https://img.test/1.jpg')
    expect(photo).toHaveAttribute('decoding', 'async')
    expect(photo).toHaveAttribute('loading', 'lazy')
    fireEvent.error(photo)
    expect(container.querySelector('img')).toBeNull()
    const tile = screen.getByRole('img', { name: 'T3' })
    expect(tile).toHaveClass('h-8')
    expect(tile.style.background).toBe(stored(placeholderBackground('a1-0')))
  })

  it('keeps the stand-in for the same src, and retries a photo that comes back', () => {
    const { container, rerender } = render(
      <SafePhoto src="https://img.test/1.jpg" alt="" seed="a1" />,
    )
    fireEvent.error(container.querySelector('img')!)
    rerender(<SafePhoto src="https://img.test/1.jpg" alt="" seed="a1" />)
    expect(container.querySelector('img')).toBeNull()
    rerender(<SafePhoto src="https://img.test/2.jpg" alt="" seed="a1" />)
    expect(container.querySelector('img')).toHaveAttribute('src', 'https://img.test/2.jpg')
    rerender(<SafePhoto src="https://img.test/1.jpg" alt="" seed="a1" />)
    expect(container.querySelector('img')).toHaveAttribute('src', 'https://img.test/1.jpg')
  })

  it('stays decorative when the photo has no alt text', () => {
    const { container } = render(<SafePhoto src="https://img.test/1.jpg" alt="" seed="a1" />)
    fireEvent.error(container.querySelector('img')!)
    expect(container.firstElementChild).toHaveAttribute('aria-hidden', 'true')
    expect(screen.queryByRole('img')).not.toBeInTheDocument()
  })
})

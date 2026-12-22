import { act, createEvent, fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { StrictMode, useState } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { placeholderBackground } from '../../lib/placeholder'
import { PhotoViewer } from './PhotoViewer'

const urls = (n: number) => Array.from({ length: n }, (_, i) => `https://img.leboncoin.fr/${i}.jpg`)

/** The viewer as the gallery drives it. */
function Gallery({ n, onClose }: { n: number; onClose: () => void }) {
  const [index, setIndex] = useState(0)
  return (
    <PhotoViewer images={urls(n)} index={index} seed="a1" onIndex={setIndex} onClose={onClose} />
  )
}

function open(n = 3) {
  const onClose = vi.fn()
  const { unmount } = render(<Gallery n={n} onClose={onClose} />)
  return { onClose, unmount }
}

const dialog = () => screen.getByRole('dialog', { name: 'Photos en plein écran' })
const stage = () => screen.getByTestId('photo-stage')
const photo = () => screen.getByRole('img')
const layer = () => stage().firstElementChild as HTMLElement
const button = (name: string) => screen.getByRole('button', { name })

/** Where the photo is drawn: its offset from the centre, and its zoom. */
function view() {
  const { transform } = layer().style
  // jsdom writes a y of 0 as no y at all.
  const [x = 0, y = 0] = /translate\((.*?)\)/.exec(transform)![1]!.split(',').map(parseFloat)
  return { x, y, scale: Number(/scale\((.*?)\)/.exec(transform)![1]) }
}

type Kind = 'mouse' | 'touch'
type At = [x: number, y: number]
const pointer = (kind: Kind, [clientX, clientY]: At, pointerId: number) => ({
  pointerType: kind,
  pointerId,
  clientX,
  clientY,
  button: 0,
})
const down = (kind: Kind, at: At, id = 1) => fireEvent.pointerDown(stage(), pointer(kind, at, id))
const move = (kind: Kind, at: At, id = 1) => fireEvent.pointerMove(stage(), pointer(kind, at, id))
const up = (kind: Kind, at: At, id = 1) => fireEvent.pointerUp(stage(), pointer(kind, at, id))
const click = (at: At) => {
  down('mouse', at)
  up('mouse', at)
}
const drag = (kind: Kind, from: At, to: At) => {
  down(kind, from)
  move(kind, to)
  up(kind, to)
}
/** A tap whose finger leaves at `time` (ms). */
const tap = (at: At, time: number) => {
  down('touch', at)
  const event = createEvent.pointerUp(stage(), pointer('touch', at, 1))
  Object.defineProperty(event, 'timeStamp', { value: time })
  fireEvent(stage(), event)
}

// A 1000 × 800 screen and 4:3 photos: whole, they are 1000 × 750. jsdom lays nothing out.
const frame = { left: 0, top: 0, width: 1000, height: 800 }
beforeEach(() => {
  Object.assign(frame, { left: 0, top: 0, width: 1000 })
  // jsdom knows no finger of these made-up events, and would refuse to capture it.
  vi.spyOn(HTMLElement.prototype, 'setPointerCapture').mockImplementation(() => {})
  vi.spyOn(HTMLDivElement.prototype, 'getBoundingClientRect').mockImplementation(
    () => new DOMRect(frame.left, frame.top, frame.width, frame.height),
  )
  vi.spyOn(HTMLImageElement.prototype, 'naturalWidth', 'get').mockReturnValue(400)
  vi.spyOn(HTMLImageElement.prototype, 'naturalHeight', 'get').mockReturnValue(300)
})
afterEach(() => {
  vi.restoreAllMocks()
})

describe('PhotoViewer', () => {
  it('shows the photo whole, its rank, and starts on « Fermer »', () => {
    open(12)
    expect(photo()).toHaveAttribute('src', '/api/v1/img?u=https%3A%2F%2Fimg.leboncoin.fr%2F0.jpg')
    expect(photo()).toHaveClass('object-contain')
    expect(photo()).toHaveAccessibleName('Photo 1 sur 12')
    expect(screen.getByText('1 / 12')).toBeInTheDocument()
    expect(button('Fermer')).toHaveFocus()
    // No touch on it zooms or scrolls the page.
    expect(dialog()).toHaveClass('touch-none')
    expect(view()).toEqual({ x: 0, y: 0, scale: 1 })
  })

  it('goes through the photos with its buttons and the arrows, round and round', async () => {
    open(3)
    await userEvent.click(button('Photo suivante'))
    expect(screen.getByText('2 / 3')).toBeInTheDocument()
    await userEvent.click(button('Photo précédente'))
    fireEvent.keyDown(window, { key: 'ArrowLeft' })
    expect(screen.getByText('3 / 3')).toBeInTheDocument()
    expect(photo()).toHaveAttribute('src', '/api/v1/img?u=https%3A%2F%2Fimg.leboncoin.fr%2F2.jpg')
    fireEvent.keyDown(window, { key: 'ArrowRight' })
    expect(screen.getByText('1 / 3')).toBeInTheDocument()
  })

  it('has neither arrows nor rank for a single photo', () => {
    open(1)
    expect(photo()).toHaveAccessibleName('Photo de l’annonce')
    expect(screen.getAllByRole('button').map((b) => b.getAttribute('aria-label'))).toEqual([
      'Dézoomer',
      'Zoomer',
      'Fermer',
    ])
    expect(screen.queryByText('1 / 1')).not.toBeInTheDocument()
    fireEvent.keyDown(window, { key: 'ArrowRight' })
    drag('touch', [600, 400], [300, 400])
    expect(photo()).toHaveAccessibleName('Photo de l’annonce')
    expect(view()).toEqual({ x: 0, y: 0, scale: 1 })
  })

  it('zooms with + and −, back to whole with 0, never past the limits', () => {
    open()
    expect(button('Dézoomer')).toHaveAttribute('aria-disabled', 'true')
    fireEvent.click(button('Dézoomer'))
    expect(view().scale).toBe(1)
    fireEvent.click(button('Zoomer'))
    expect(view().scale).toBe(1.5)
    expect(button('Dézoomer')).not.toHaveAttribute('aria-disabled')
    fireEvent.keyDown(window, { key: '-' })
    expect(view().scale).toBe(1)
    for (const key of ['+', '=', '+', '+', '+']) fireEvent.keyDown(window, { key })
    expect(view().scale).toBe(5)
    expect(button('Zoomer')).toHaveAttribute('aria-disabled', 'true')
    fireEvent.keyDown(window, { key: '0' })
    expect(view()).toEqual({ x: 0, y: 0, scale: 1 })
  })

  it('leaves the browser its own shortcuts and the keys it does not use', () => {
    open()
    // fireEvent returns false when the default was prevented.
    expect(fireEvent.keyDown(window, { key: '+', ctrlKey: true })).toBe(true)
    expect(fireEvent.keyDown(window, { key: 'ArrowRight', altKey: true })).toBe(true)
    expect(fireEvent.keyDown(window, { key: '-', metaKey: true })).toBe(true)
    expect(fireEvent.keyDown(window, { key: 'Tab' })).toBe(true)
    expect(screen.getByText('1 / 3')).toBeInTheDocument()
    expect(view().scale).toBe(1)
    expect(fireEvent.keyDown(window, { key: '+' })).toBe(false)
  })

  it('zooms where the mouse clicks, gliding unless motion is reduced, and back', () => {
    open()
    // 100 right of the centre and 40 above it.
    click([600, 360])
    expect(view()).toEqual({ x: -150, y: 60, scale: 2.5 })
    expect(layer()).toHaveClass('transition-transform', 'motion-reduce:transition-none')
    click([300, 300])
    expect(view()).toEqual({ x: 0, y: 0, scale: 1 })
  })

  it('moves the enlarged photo with a drag, to its edges, and does not take it for a click', () => {
    open()
    click([500, 400])
    drag('mouse', [500, 400], [450, 430])
    expect(view()).toEqual({ x: -50, y: 30, scale: 2.5 })
    expect(layer()).not.toHaveClass('transition-transform')
    // 2500 × 1875 in 1000 × 800: 750 and 537.5 to spare.
    drag('mouse', [0, 0], [3000, 3000])
    expect(view()).toEqual({ x: 750, y: 537.5, scale: 2.5 })
    // The mouse passing by, no button held, moves nothing.
    move('mouse', [10, 10])
    expect(view()).toEqual({ x: 750, y: 537.5, scale: 2.5 })
  })

  it('does nothing of a mouse’s drag over a whole photo, or of its other buttons', () => {
    open()
    drag('mouse', [600, 400], [200, 400])
    expect(view()).toEqual({ x: 0, y: 0, scale: 1 })
    fireEvent.pointerDown(stage(), { ...pointer('mouse', [600, 400], 1), button: 2 })
    up('mouse', [600, 400])
    expect(view().scale).toBe(1)
    expect(screen.getByText('1 / 3')).toBeInTheDocument()
  })

  it('zooms around the pointer with the wheel, and keeps the page still', () => {
    open()
    const wheel = (deltaY: number) =>
      fireEvent.wheel(stage(), { deltaY, clientX: 700, clientY: 400 })
    expect(wheel(-100)).toBe(false)
    const { scale, x, y } = view()
    expect(scale).toBeCloseTo(Math.exp(0.2))
    // 200 right of the centre: that spot has not moved.
    expect((200 - x) / scale).toBeCloseTo(200)
    expect(y).toBeCloseTo(0)
    wheel(100)
    wheel(100)
    expect(view()).toEqual({ x: 0, y: 0, scale: 1 })
  })

  /** One of Safari's pinch events; true when the page was kept from zooming. */
  const gesture = (type: string, scale: number, [clientX, clientY]: At = [500, 400]) => {
    const event = new Event(type, { bubbles: true, cancelable: true })
    fireEvent(stage(), Object.assign(event, { scale, clientX, clientY }))
    return event.defaultPrevented
  }

  it('zooms around the pointer with a Mac trackpad’s pinch in Safari, not the page', () => {
    open()
    expect(gesture('gesturestart', 1, [700, 400])).toBe(true)
    expect(gesture('gesturechange', 1.5, [700, 400])).toBe(true)
    expect(view()).toEqual({ x: -100, y: 0, scale: 1.5 })
    // The scale counts from the start of the pinch, not from the last event.
    gesture('gesturechange', 2, [700, 400])
    expect(view().scale).toBeCloseTo(2)
    expect(view().x).toBeCloseTo(-200)
    expect(gesture('gestureend', 2, [700, 400])).toBe(true)
    // The next pinch goes on from there.
    gesture('gesturestart', 1)
    gesture('gesturechange', 0.75)
    expect(view().scale).toBeCloseTo(1.5)
    gesture('gestureend', 0.75)
    // Nothing without a start.
    gesture('gesturechange', 3)
    expect(view().scale).toBeCloseTo(1.5)
  })

  it('zooms once on an iPhone, which sends the pinch as fingers and as gestures', () => {
    open()
    down('touch', [450, 400], 1)
    down('touch', [550, 400], 2)
    expect(gesture('gesturestart', 1)).toBe(true)
    move('touch', [400, 400], 1)
    move('touch', [600, 400], 2)
    expect(gesture('gesturechange', 2)).toBe(true)
    expect(view()).toEqual({ x: 0, y: 0, scale: 2 })
    up('touch', [400, 400], 1)
    up('touch', [600, 400], 2)
    // A late one, the fingers already gone.
    gesture('gesturechange', 2.2)
    expect(gesture('gestureend', 2.2)).toBe(true)
    expect(view()).toEqual({ x: 0, y: 0, scale: 2 })
  })

  it('zooms between two fingers, which bring the photo along', () => {
    open()
    down('touch', [450, 400], 1)
    down('touch', [550, 400], 2)
    move('touch', [400, 400], 1)
    move('touch', [600, 400], 2)
    expect(view()).toEqual({ x: 0, y: 0, scale: 2 })
    // Both 30 to the right.
    move('touch', [430, 400], 1)
    move('touch', [630, 400], 2)
    expect(view()).toEqual({ x: 30, y: 0, scale: 2 })
    // One leaves: the other goes on moving the photo, from where it is.
    up('touch', [630, 400], 2)
    move('touch', [420, 400], 1)
    expect(view()).toEqual({ x: 20, y: 0, scale: 2 })
    up('touch', [420, 400], 1)
    expect(view()).toEqual({ x: 20, y: 0, scale: 2 })
    expect(screen.getByText('1 / 3')).toBeInTheDocument()
  })

  it('does not take the end of a pinch for a swipe or a tap', () => {
    open()
    down('touch', [400, 400], 1)
    down('touch', [600, 400], 2)
    up('touch', [600, 400], 2)
    move('touch', [100, 400], 1)
    up('touch', [100, 400], 1)
    expect(screen.getByText('1 / 3')).toBeInTheDocument()
    expect(view()).toEqual({ x: 0, y: 0, scale: 1 })
  })

  it('zooms on a double tap and back, not on two taps apart in time or place', () => {
    open()
    tap([600, 400], 1000)
    expect(view().scale).toBe(1)
    tap([600, 400], 1400)
    expect(view().scale).toBe(1)
    tap([700, 400], 1500)
    expect(view().scale).toBe(1)
    tap([705, 400], 1700)
    expect(view()).toEqual({ x: -307.5, y: 0, scale: 2.5 })
    // A third tap starts anew.
    tap([705, 400], 1750)
    expect(view().scale).toBe(2.5)
    tap([705, 400], 1800)
    expect(view().scale).toBe(1)
  })

  it('changes the photo on a swipe sideways, which it follows', () => {
    open()
    down('touch', [600, 400])
    move('touch', [500, 410])
    expect(view()).toEqual({ x: -100, y: 0, scale: 1 })
    up('touch', [500, 410])
    expect(screen.getByText('2 / 3')).toBeInTheDocument()
    expect(view()).toEqual({ x: 0, y: 0, scale: 1 })
    drag('touch', [300, 400], [400, 400])
    expect(screen.getByText('1 / 3')).toBeInTheDocument()
  })

  it('springs back from a swipe too short, vertical, or taken over by the system', () => {
    open()
    drag('touch', [600, 400], [540, 400])
    expect(view().x).toBe(0)
    drag('touch', [600, 400], [500, 100])
    expect(view().x).toBe(0)
    down('touch', [600, 400])
    move('touch', [400, 400])
    fireEvent.pointerCancel(stage(), pointer('touch', [400, 400], 1))
    expect(view().x).toBe(0)
    expect(screen.getByText('1 / 3')).toBeInTheDocument()
  })

  it('moves an enlarged photo under a finger instead of changing it, and the next one is whole', () => {
    open()
    click([500, 400])
    drag('touch', [600, 400], [400, 400])
    expect(view()).toEqual({ x: -200, y: 0, scale: 2.5 })
    expect(screen.getByText('1 / 3')).toBeInTheDocument()
    fireEvent.keyDown(window, { key: 'ArrowRight' })
    expect(screen.getByText('2 / 3')).toBeInTheDocument()
    expect(view()).toEqual({ x: 0, y: 0, scale: 1 })
  })

  it('keeps the photo in its frame when the window changes size', () => {
    open()
    click([500, 400])
    drag('mouse', [0, 400], [900, 400])
    expect(view().x).toBe(750)
    frame.width = 600
    act(() => void window.dispatchEvent(new Event('resize')))
    // 600 × 450 whole, 1500 wide enlarged: 450 to spare.
    expect(view()).toEqual({ x: 450, y: 0, scale: 2.5 })
  })

  it('puts a stand-in for a photo that fails, which does not zoom, and tries the next one', () => {
    open()
    click([500, 400])
    fireEvent.error(photo())
    expect(photo().tagName).toBe('SPAN')
    expect(photo()).toHaveAccessibleName('Photo 1 sur 3')
    expect(button('Zoomer')).toHaveAttribute('aria-disabled', 'true')
    click([500, 400])
    fireEvent.click(button('Zoomer'))
    down('touch', [450, 400], 1)
    down('touch', [550, 400], 2)
    move('touch', [700, 400], 2)
    expect(view()).toEqual({ x: 0, y: 0, scale: 1 })
    up('touch', [450, 400], 1)
    up('touch', [700, 400], 2)
    fireEvent.click(button('Photo suivante'))
    expect(photo().tagName).toBe('IMG')
  })

  const gliding = () => layer().classList.contains('transition-transform')
  /** Enlarged by a click, which glides: what comes next must not. */
  const enlarge = () => {
    click([500, 400])
    expect(view()).toEqual({ x: 0, y: 0, scale: 2.5 })
    expect(gliding()).toBe(true)
  }

  it('takes a point from the centre of the frame, wherever the frame is', () => {
    Object.assign(frame, { left: 100, top: 50 })
    open()
    click([700, 410])
    expect(view()).toEqual({ x: -150, y: 60, scale: 2.5 })
  })

  it('glides to the zoom of a button or a key, and follows everything else at once', () => {
    open()
    expect(gliding()).toBe(false)
    fireEvent.click(button('Zoomer'))
    expect(gliding()).toBe(true)
    fireEvent.click(button('Dézoomer'))
    expect(view().scale).toBe(1)

    enlarge()
    fireEvent.wheel(stage(), { deltaY: -10, clientX: 500, clientY: 400 })
    expect(gliding()).toBe(false)
    fireEvent.keyDown(window, { key: '0' })
    expect(gliding()).toBe(true)

    enlarge()
    gesture('gesturestart', 1)
    gesture('gesturechange', 1.1)
    gesture('gestureend', 1.1)
    expect(gliding()).toBe(false)
    fireEvent.keyDown(window, { key: '0' })

    enlarge()
    down('touch', [450, 400], 1)
    down('touch', [550, 400], 2)
    move('touch', [560, 400], 2)
    expect(gliding()).toBe(false)
    up('touch', [450, 400], 1)
    up('touch', [560, 400], 2)
    fireEvent.keyDown(window, { key: '0' })

    enlarge()
    act(() => void window.dispatchEvent(new Event('resize')))
    expect(gliding()).toBe(false)
    fireEvent.keyDown(window, { key: '0' })

    enlarge()
    fireEvent.keyDown(window, { key: 'ArrowRight' })
    expect(gliding()).toBe(false)

    enlarge()
    fireEvent.error(photo())
    expect(gliding()).toBe(false)
  })

  it('holds a zoom asked for too early to the photo’s shape, once it is loaded', () => {
    const width = vi.spyOn(HTMLImageElement.prototype, 'naturalWidth', 'get').mockReturnValue(0)
    open()
    // Its shape unknown, the frame stands in: 600 to spare above and below, not 537.5.
    click([500, 0])
    expect(view()).toEqual({ x: 0, y: 600, scale: 2.5 })
    expect(gliding()).toBe(true)
    width.mockReturnValue(400)
    fireEvent.load(photo())
    expect(view()).toEqual({ x: 0, y: 537.5, scale: 2.5 })
    expect(gliding()).toBe(false)
  })

  it('pinches up and down as well as sideways, around the middle of the fingers', () => {
    open()
    // 100 and 200 below the centre, then twice as far apart.
    down('touch', [500, 500], 1)
    down('touch', [500, 600], 2)
    move('touch', [500, 450], 1)
    move('touch', [500, 650], 2)
    expect(view()).toEqual({ x: 0, y: -150, scale: 2 })
  })

  it('goes on with a drag from where a key or a new size put the photo', () => {
    open()
    down('mouse', [500, 400])
    fireEvent.keyDown(window, { key: '+' })
    move('mouse', [450, 400])
    expect(view()).toEqual({ x: -50, y: 0, scale: 1.5 })
    up('mouse', [450, 400])
    fireEvent.keyDown(window, { key: '0' })

    enlarge()
    drag('mouse', [0, 400], [900, 400])
    down('mouse', [500, 400])
    frame.width = 600
    act(() => void window.dispatchEvent(new Event('resize')))
    expect(view().x).toBe(450)
    // The frame's centre has moved 200 to the left with its size: so has the pointer's place.
    move('mouse', [250, 400])
    expect(view().x).toBe(400)
    // Another photo under the pointer: it is whole, there is nothing to drag.
    fireEvent.keyDown(window, { key: 'ArrowRight' })
    move('mouse', [100, 400])
    expect(view()).toEqual({ x: 0, y: 0, scale: 1 })
  })

  it('leaves a single photo as it is when asked for the next one', () => {
    open(1)
    enlarge()
    fireEvent.keyDown(window, { key: 'ArrowRight' })
    expect(view().scale).toBe(2.5)
  })

  it('zooms with « = », the + key without Shift', () => {
    open()
    fireEvent.keyDown(window, { key: '=' })
    expect(view().scale).toBe(1.5)
  })

  it('starts a trackpad’s pinch over when the last one never ended, and yields to fingers', () => {
    open()
    gesture('gesturestart', 1)
    gesture('gesturechange', 2)
    gesture('gesturestart', 1)
    expect(view().scale).toBe(2)
    down('touch', [500, 400])
    gesture('gesturechange', 1.5)
    expect(view().scale).toBe(2)
  })

  it('keeps hold of the pointer past the edge of the window', () => {
    open()
    down('mouse', [500, 400], 7)
    expect(HTMLElement.prototype.setPointerCapture).toHaveBeenCalledWith(7)
  })

  it('drops the swipe under way when a second finger comes', () => {
    open()
    down('touch', [600, 400], 1)
    move('touch', [500, 400], 1)
    expect(view().x).toBe(-100)
    down('touch', [700, 400], 2)
    expect(view().x).toBe(0)
  })

  it('tells a press from a drag by 8 pixels, and a drag stays one back at its start', () => {
    open()
    down('mouse', [500, 400])
    move('mouse', [505, 400])
    up('mouse', [505, 400])
    expect(view().scale).toBe(2.5)
    down('mouse', [500, 300])
    move('mouse', [508, 300])
    expect(view().x).toBe(-7.5 + 8)
    move('mouse', [450, 330])
    expect(view()).toEqual({ x: -57.5, y: 30, scale: 2.5 })
    move('mouse', [502, 300])
    expect(view()).toEqual({ x: -5.5, y: 0, scale: 2.5 })
    up('mouse', [502, 300])
    expect(view().scale).toBe(2.5)
  })

  it('follows a swipe only when it is more sideways than not', () => {
    open()
    down('touch', [600, 300])
    move('touch', [500, 400])
    expect(view().x).toBe(0)
  })

  it('changes the photo from 64 pixels on; under that, it glides back', () => {
    open()
    drag('touch', [600, 400], [537, 400])
    expect(screen.getByText('1 / 3')).toBeInTheDocument()
    expect(gliding()).toBe(true)
    down('touch', [600, 400])
    move('touch', [536, 400])
    expect(gliding()).toBe(false)
    up('touch', [536, 400])
    expect(screen.getByText('2 / 3')).toBeInTheDocument()
  })

  it('takes two taps for one double tap up to 300 ms and 30 pixels', () => {
    open()
    tap([500, 400], 1000)
    tap([530, 400], 1300)
    expect(view().scale).toBe(2.5)
  })

  it('does not take the two fingers of a pinch, lifted at once, for a double tap', () => {
    open()
    down('touch', [490, 400], 1)
    down('touch', [510, 400], 2)
    up('touch', [510, 400], 2)
    up('touch', [490, 400], 1)
    expect(view().scale).toBe(1)
  })

  it('goes on with the finger left when the system takes the other, and ignores a stranger', () => {
    open()
    const cancel = (id: number) =>
      fireEvent.pointerCancel(stage(), pointer('touch', [500, 400], id))
    tap([500, 400], 1000)
    cancel(9)
    tap([500, 400], 1100)
    expect(view().scale).toBe(2.5)
    down('touch', [450, 400], 1)
    down('touch', [550, 400], 2)
    cancel(2)
    move('touch', [420, 400], 1)
    expect(view()).toEqual({ x: -30, y: 0, scale: 2.5 })
  })

  it('says with the cursor what a click does, and has nothing to say over a stand-in', () => {
    open()
    expect(photo()).toHaveAttribute('draggable', 'false')
    expect(layer()).toHaveClass('flex size-full items-center justify-center', { exact: true })
    expect(stage()).toHaveClass('absolute', 'inset-0', 'overflow-hidden', 'cursor-zoom-in')
    expect(button('Zoomer')).not.toHaveAttribute('aria-disabled')
    expect(button('Fermer')).not.toHaveAttribute('aria-disabled')
    expect(button('Fermer')).toHaveClass('size-11')
    enlarge()
    expect(stage()).toHaveClass('cursor-zoom-out')
    fireEvent.error(photo())
    expect(stage()).toHaveClass('absolute inset-0 overflow-hidden', { exact: true })
    // The colour the gallery behind gives the same photo.
    const probe = document.createElement('i')
    probe.style.background = placeholderBackground('a1-0')
    expect(photo().style.background).toBe(probe.style.background)
  })

  it('opens once, listens once, and lets go of a closed dialog', () => {
    const proto = HTMLDialogElement.prototype
    const showModal = vi.fn(function (this: HTMLDialogElement) {
      this.setAttribute('open', '')
    })
    Object.assign(proto, { showModal })
    try {
      // React runs every effect twice there, as it may when it brings a page back.
      const { unmount } = render(<Gallery n={3} onClose={() => {}} />, { wrapper: StrictMode })
      expect(showModal).toHaveBeenCalledTimes(1)
      fireEvent.wheel(stage(), { deltaY: -100, clientX: 500, clientY: 400 })
      expect(view().scale).toBeCloseTo(Math.exp(0.2))
      const closed = dialog()
      unmount()
      for (const type of ['gesturestart', 'gesturechange', 'gestureend'])
        expect(closed.dispatchEvent(new Event(type, { cancelable: true }))).toBe(true)
    } finally {
      Reflect.deleteProperty(proto, 'showModal')
    }
  })

  it('closes with its button, or when the browser closes it (Escape)', async () => {
    const { onClose } = open()
    await userEvent.click(button('Fermer'))
    expect(onClose).toHaveBeenCalledTimes(1)
    fireEvent(dialog(), new Event('close'))
    expect(onClose).toHaveBeenCalledTimes(2)
  })

  it('closes the real dialog before telling the page, and lets go of the keyboard', () => {
    // What jsdom lacks and every browser has.
    const proto = HTMLDialogElement.prototype
    const showModal = vi.fn(function (this: HTMLDialogElement) {
      this.setAttribute('open', '')
    })
    const nativeClose = vi.fn(function (this: HTMLDialogElement) {
      this.removeAttribute('open')
      this.dispatchEvent(new Event('close'))
    })
    Object.assign(proto, { showModal, close: nativeClose })
    try {
      const { onClose, unmount } = open()
      expect(showModal).toHaveBeenCalledTimes(1)
      fireEvent.click(button('Fermer'))
      expect(nativeClose).toHaveBeenCalledTimes(1)
      expect(onClose).toHaveBeenCalledTimes(1)
      unmount()
      expect(fireEvent.keyDown(window, { key: 'ArrowRight' })).toBe(true)
    } finally {
      Reflect.deleteProperty(proto, 'showModal')
      Reflect.deleteProperty(proto, 'close')
    }
  })
})

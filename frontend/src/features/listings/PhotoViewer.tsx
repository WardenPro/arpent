import { ChevronLeft, ChevronRight, X, ZoomIn, ZoomOut, type LucideIcon } from 'lucide-react'
import { useEffect, useEffectEvent, useRef, useState, type PointerEvent, type Ref } from 'react'
import { imageUrl } from '../../api/client'
import { PlaceholderPhoto } from '../../components/PlaceholderPhoto'
import {
  bounded,
  FIT,
  fitted,
  MAX_SCALE,
  MIN_SCALE,
  wheelFactor,
  zoomAround,
  type Point,
  type View,
} from './photoZoom'

/** What a click or a double tap zooms to. */
const CLICK_SCALE = 2.5
/** What each press of + or − multiplies or divides the zoom by. */
const STEP = 1.5
/** Travel before a press counts as a drag rather than a click, as in useSwipeToClose. */
const SLOP_PX = 8
/** How far a finger drags the photo sideways before letting go changes it. */
const SWIPE_AT_PX = 64
/** Two taps this close, in time and in place, are a double tap. */
const DOUBLE_TAP_MS = 300
const DOUBLE_TAP_PX = 30

// Stryker disable next-line StringLiteral: another word in place of '' adds a class no rule styles
const NO_CLASS = ''

const GESTURES = ['gesturestart', 'gesturechange', 'gestureend']

const CENTRE: Point = { x: 0, y: 0 }

/** Where the fingers and the photo were when the current drag or pinch began. */
interface Gesture {
  view: View
  /** The finger, or the middle of two. */
  from: Point
  /** Between the two fingers; 0 with a single one. */
  spread: number
}

/** Safari's own pinch events, which TypeScript does not know. */
interface SafariGesture extends Event {
  /** From 1 at the start of the pinch. */
  scale: number
  clientX: number
  clientY: number
}

const distance = (a: Point, b: Point) => Math.hypot(a.x - b.x, a.y - b.y)

/** The finger, or the middle of the first two and how far apart they are. */
function grip(points: Point[]): { at: Point; spread: number } {
  const [a = CENTRE, b] = points
  if (!b) return { at: a, spread: 0 }
  // Never 0: the pinch divides by it.
  return { at: { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }, spread: Math.max(1, distance(a, b)) }
}

/**
 * An ad's photos in full screen, one at a time, mounted only while open. A
 * native <dialog> as in Modal: focus trap and Escape come from the browser.
 *
 * Mouse: a click zooms on the spot and back, the wheel or a trackpad's pinch
 * zooms around the pointer, a drag moves the enlarged photo. Touch: pinch, double tap, drag, and
 * a swipe sideways changes a photo that is not enlarged. Keyboard: ← → + − 0.
 * Before the first photo comes the last one, and the other way round.
 */
export function PhotoViewer({
  images,
  index,
  seed,
  onIndex,
  onClose,
}: {
  images: string[]
  index: number
  /** The ad's id: the colour of the stand-in for a photo that fails. */
  seed: string
  onIndex: (index: number) => void
  /** Called once the dialog is closed: the page can take the focus back. */
  onClose: () => void
}) {
  const dialogRef = useRef<HTMLDialogElement>(null)
  const closeRef = useRef<HTMLButtonElement>(null)
  const stageRef = useRef<HTMLDivElement>(null)
  const photoRef = useRef<HTMLImageElement>(null)

  const [view, setView] = useState(FIT)
  // The view last asked for: several moves can come between two renders.
  const latest = useRef(FIT)
  /** Pixels a swipe drags the photo by. */
  const [swipe, setSwipe] = useState(0)
  // A click or a button glides to its zoom; a finger or a wheel is followed at once.
  const [glide, setGlide] = useState(false)
  const [failed, setFailed] = useState(false)

  const fingers = useRef(new Map<number, Point>())
  // Stryker disable next-line ObjectLiteral: the first finger down sets it before anything reads it
  const gesture = useRef<Gesture>({ view: FIT, from: CENTRE, spread: 0 })
  // Of the whole touch, from the first finger down to the last one up.
  // Stryker disable next-line BooleanLiteral: the first finger down sets it before anything reads it
  const moved = useRef(false)
  // Stryker disable next-line BooleanLiteral: the first finger down sets it before anything reads it
  const pinched = useRef(false)
  // Decided once per touch: true sideways, false vertical, null not yet.
  const sideways = useRef<boolean | null>(null)
  const lastTap = useRef<{ at: Point; time: number } | null>(null)

  /** The scale last reported by a Mac trackpad's pinch in Safari; null outside of one. */
  const trackpad = useRef<number | null>(null)

  const several = images.length > 1
  const zoomed = view.scale > MIN_SCALE

  /** A pointer's place from the centre of the frame. */
  const pointOf = (e: { clientX: number; clientY: number }): Point => {
    const box = stageRef.current!.getBoundingClientRect()
    return {
      x: e.clientX - box.left - box.width / 2,
      y: e.clientY - box.top - box.height / 2,
    }
  }

  const show = (next: View, gliding: boolean) => {
    const frame = stageRef.current!.getBoundingClientRect()
    const photo = photoRef.current
    const natural = { width: photo?.naturalWidth ?? 0, height: photo?.naturalHeight ?? 0 }
    latest.current = bounded(next, fitted(natural, frame), frame)
    setView(latest.current)
    setGlide(gliding)
  }

  /** The drag or pinch goes on from here: a finger came or left, or the view changed under it. */
  const regrip = () => {
    const { at, spread } = grip([...fingers.current.values()])
    gesture.current = { view: latest.current, from: at, spread }
  }

  const zoomTo = (scale: number, at: Point, gliding: boolean) => {
    // A stand-in has nothing more to show from closer.
    if (failed) return
    show(zoomAround(latest.current, scale, at), gliding)
    regrip()
  }
  const zoomBy = (factor: number) => zoomTo(latest.current.scale * factor, CENTRE, true)
  const toggleZoom = (at: Point) =>
    zoomTo(latest.current.scale > MIN_SCALE ? MIN_SCALE : CLICK_SCALE, at, true)

  const go = (step: number) => {
    if (!several) return
    setFailed(false)
    setSwipe(0)
    show(FIT, false)
    regrip()
    onIndex((index + step + images.length) % images.length)
  }

  const close = () => {
    const dialog = dialogRef.current
    // Closed by the browser first: until then the page behind is inert and
    // cannot take the focus back. jsdom has no close().
    if (dialog && typeof dialog.close === 'function') dialog.close()
    else onClose()
  }

  const onKey = useEffectEvent((e: KeyboardEvent) => {
    // Ctrl + and Ctrl − are the browser's own zoom.
    if (e.ctrlKey || e.metaKey || e.altKey) return
    if (e.key === 'ArrowLeft') go(-1)
    else if (e.key === 'ArrowRight') go(1)
    else if (e.key === '+' || e.key === '=') zoomBy(STEP)
    else if (e.key === '-') zoomBy(1 / STEP)
    else if (e.key === '0') zoomTo(MIN_SCALE, CENTRE, true)
    else return
    e.preventDefault()
  })
  const onWheel = useEffectEvent((e: WheelEvent) => {
    // Neither the page behind scrolls, nor the browser zooms (a trackpad's pinch).
    e.preventDefault()
    zoomTo(latest.current.scale * wheelFactor(e), pointOf(e), false)
  })
  /**
   * On a Mac, Safari sends a trackpad's pinch as gesture events, not as a wheel.
   * On an iPhone it sends them on top of the fingers' own pointer events, which
   * already zoom: there, they are only kept from zooming the page.
   */
  const onGesture = useEffectEvent((e: SafariGesture) => {
    e.preventDefault()
    const last = trackpad.current
    trackpad.current = e.type === 'gestureend' || fingers.current.size > 0 ? null : e.scale
    if (e.type !== 'gesturechange' || last === null || trackpad.current === null) return
    zoomTo((latest.current.scale * e.scale) / last, pointOf(e), false)
  })
  // The phone turned, the window resized: the bounds are not the same any more.
  const onResize = useEffectEvent(() => {
    show(latest.current, false)
    regrip()
  })

  useEffect(
    () => {
      const dialog = dialogRef.current!
      if (!dialog.open) {
        // jsdom has no showModal; being open is enough to render it there.
        if (typeof dialog.showModal === 'function') dialog.showModal()
        else dialog.open = true
      }
      closeRef.current!.focus()
      const key = (e: KeyboardEvent) => onKey(e)
      const wheel = (e: WheelEvent) => onWheel(e)
      const gesture = (e: Event) => onGesture(e as SafariGesture)
      const resize = () => onResize()
      // On the window: a click on the photo takes the focus out of the buttons.
      window.addEventListener('keydown', key)
      window.addEventListener('resize', resize)
      // Not through React, whose wheel listeners are passive: preventDefault does nothing there.
      dialog.addEventListener('wheel', wheel)
      for (const type of GESTURES) dialog.addEventListener(type, gesture)
      return () => {
        window.removeEventListener('keydown', key)
        window.removeEventListener('resize', resize)
        dialog.removeEventListener('wheel', wheel)
        for (const type of GESTURES) dialog.removeEventListener(type, gesture)
      }
    },
    // Stryker disable next-line ArrayDeclaration: a constant in the list never changes either
    [],
  )

  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return
    // The drag goes on past the edge of the window.
    e.currentTarget.setPointerCapture(e.pointerId)
    fingers.current.set(e.pointerId, pointOf(e))
    moved.current = false
    sideways.current = null
    // Two at once, and the touch stays a pinch until its last finger is up.
    pinched.current = fingers.current.size > 1
    setSwipe(0)
    regrip()
  }

  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    if (!fingers.current.has(e.pointerId)) return
    fingers.current.set(e.pointerId, pointOf(e))
    const { view: start, from, spread: before } = gesture.current
    const { at, spread } = grip([...fingers.current.values()])
    if (before > 0) {
      if (!failed) show(zoomAround(start, (start.scale * spread) / before, from, at), false)
      return
    }
    const dx = at.x - from.x
    const dy = at.y - from.y
    if (!moved.current && !pinched.current) {
      if (Math.hypot(dx, dy) < SLOP_PX) return
      moved.current = true
      sideways.current = Math.abs(dx) > Math.abs(dy)
    }
    if (start.scale > MIN_SCALE) show({ ...start, x: start.x + dx, y: start.y + dy }, false)
    else if (swipes(e)) {
      setGlide(false)
      setSwipe(dx)
    }
  }

  /** A finger, alone since the start of the touch, dragging a whole photo sideways. */
  const swipes = (e: PointerEvent) =>
    several && e.pointerType !== 'mouse' && !pinched.current && sideways.current === true

  const onPointerUp = (e: PointerEvent<HTMLDivElement>) => {
    if (!fingers.current.delete(e.pointerId)) return
    const { view: start, from } = gesture.current
    regrip()
    if (pinched.current) return
    const at = pointOf(e)
    if (!moved.current) {
      press(at, e)
      return
    }
    lastTap.current = null
    if (start.scale > MIN_SCALE || !swipes(e)) return
    const dx = at.x - from.x
    if (Math.abs(dx) < SWIPE_AT_PX) {
      springBack()
      return
    }
    // To the left, the next one.
    go(-Math.sign(dx))
  }

  /** A press that did not move: a mouse's click, or a finger's tap, which acts on the second. */
  const press = (at: Point, e: PointerEvent) => {
    if (e.pointerType === 'mouse') {
      toggleZoom(at)
      return
    }
    const last = lastTap.current
    if (
      last &&
      e.timeStamp - last.time <= DOUBLE_TAP_MS &&
      distance(at, last.at) <= DOUBLE_TAP_PX
    ) {
      lastTap.current = null
      toggleZoom(at)
    } else lastTap.current = { at, time: e.timeStamp }
  }

  const springBack = () => {
    setGlide(true)
    setSwipe(0)
  }

  // The system took the touch over (a notification, a gesture of its own): nothing was asked.
  const onPointerCancel = (e: PointerEvent<HTMLDivElement>) => {
    if (!fingers.current.delete(e.pointerId)) return
    lastTap.current = null
    regrip()
    springBack()
  }

  const name = several ? `Photo ${index + 1} sur ${images.length}` : 'Photo de l’annonce'
  const cursor = failed
    ? NO_CLASS
    : zoomed
      ? 'cursor-zoom-out active:cursor-grabbing'
      : 'cursor-zoom-in'
  return (
    // Dark in both themes, so fixed colours rather than the theme's. No touch
    // on it scrolls or zooms the page (touch-none).
    <dialog
      ref={dialogRef}
      onClose={onClose}
      aria-label="Photos en plein écran"
      className="fixed inset-0 m-0 h-dvh max-h-none w-full max-w-none touch-none overflow-hidden overscroll-none border-0 bg-neutral-950 p-0 text-white select-none backdrop:bg-black"
    >
      <div
        ref={stageRef}
        data-testid="photo-stage"
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerCancel}
        className={`absolute inset-0 overflow-hidden ${cursor}`}
      >
        {/* Keyed by its place: a new photo never glides from the last one's zoom. */}
        <div
          key={index}
          style={{
            transform: `translate(${view.x + swipe}px, ${view.y}px) scale(${view.scale})`,
          }}
          className={`flex size-full items-center justify-center ${glide ? 'transition-transform duration-200 motion-reduce:transition-none' : NO_CLASS}`}
        >
          {failed ? (
            <PlaceholderPhoto seed={`${seed}-${index}`} label={name} className="w-full max-w-2xl" />
          ) : (
            <img
              ref={photoRef}
              src={imageUrl(images[index]!)}
              alt={name}
              draggable={false}
              decoding="async"
              // Its shape is known only now: a zoom asked for before is held to it.
              onLoad={() => show(latest.current, false)}
              onError={() => {
                setFailed(true)
                show(FIT, false)
              }}
              className="size-full object-contain"
            />
          )}
        </div>
      </div>

      {/* Over the photo, and only the buttons take the touch: a pinch can start between them. */}
      <div className="pointer-events-none absolute inset-x-0 top-0 flex items-center gap-2 pt-[calc(0.5rem+env(safe-area-inset-top))] pr-[calc(0.5rem+env(safe-area-inset-right))] pl-[calc(0.5rem+env(safe-area-inset-left))]">
        {several && (
          <p
            aria-live="polite"
            className="rounded-full bg-black/60 px-3 py-1.5 text-sm font-medium tabular-nums"
          >
            {index + 1} / {images.length}
          </p>
        )}
        <div className="ml-auto flex gap-2">
          <Control
            icon={ZoomOut}
            label="Dézoomer"
            off={failed || !zoomed}
            onClick={() => zoomBy(1 / STEP)}
          />
          <Control
            icon={ZoomIn}
            label="Zoomer"
            off={failed || view.scale >= MAX_SCALE}
            onClick={() => zoomBy(STEP)}
          />
          <Control ref={closeRef} icon={X} label="Fermer" onClick={close} />
        </div>
      </div>
      {several && (
        <>
          <Control
            icon={ChevronLeft}
            label="Photo précédente"
            onClick={() => go(-1)}
            className="absolute top-1/2 left-[calc(0.5rem+env(safe-area-inset-left))] -translate-y-1/2"
          />
          <Control
            icon={ChevronRight}
            label="Photo suivante"
            onClick={() => go(1)}
            className="absolute top-1/2 right-[calc(0.5rem+env(safe-area-inset-right))] -translate-y-1/2"
          />
        </>
      )}
    </dialog>
  )
}

/** A round 44 px button, readable over any photo. */
function Control({
  ref,
  icon: Icon,
  label,
  onClick,
  off = false,
  className = NO_CLASS,
}: {
  ref?: Ref<HTMLButtonElement>
  icon: LucideIcon
  label: string
  onClick: () => void
  /** Nothing to do now. Said, not `disabled`: the button would lose the focus at the last step. */
  off?: boolean
  className?: string
}) {
  return (
    <button
      ref={ref}
      type="button"
      onClick={onClick}
      aria-label={label}
      aria-disabled={off || undefined}
      className={`pointer-events-auto flex size-11 items-center justify-center rounded-full bg-black/60 text-white hover:bg-black/80 focus-visible:outline-2 focus-visible:outline-white aria-disabled:cursor-default aria-disabled:text-white/40 ${className}`}
    >
      <Icon size={22} aria-hidden />
    </button>
  )
}

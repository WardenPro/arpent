import { useSyncExternalStore } from 'react'

/** Below Tailwind's `md` breakpoint: the phone layout, where the rail is a drawer. */
export function narrowScreen(): boolean {
  return typeof window.matchMedia === 'function' && window.matchMedia('(max-width: 767px)').matches
}

function onWidth(tell: () => void) {
  window.addEventListener('resize', tell)
  return () => window.removeEventListener('resize', tell)
}

/** `narrowScreen`, followed as the window is resized or the phone turned. */
export const useNarrowScreen = () => useSyncExternalStore(onWidth, narrowScreen)

/** The reader asked the system for less motion: a camera move jumps instead of flying. */
export function reducedMotion(): boolean {
  return (
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches
  )
}

/** Room for two panes side by side: the split view opens by itself only there. */
export function wideScreen(): boolean {
  return typeof window.matchMedia === 'function' && window.matchMedia('(min-width: 1024px)').matches
}

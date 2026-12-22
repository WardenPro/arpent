import { useSyncExternalStore } from 'react'
import { narrowScreen } from './screen'

function subscribe(onChange: () => void) {
  window.addEventListener('resize', onChange)
  return () => window.removeEventListener('resize', onChange)
}

/** `narrowScreen`, re-rendering when the window is resized or the phone turned. */
export function useNarrowScreen(): boolean {
  return useSyncExternalStore(subscribe, narrowScreen)
}

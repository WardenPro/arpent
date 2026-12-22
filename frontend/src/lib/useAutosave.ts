import { useCallback, useEffect, useRef } from 'react'

/** The pause in typing after which what was typed is saved. */
export const AUTOSAVE_MS = 700

/**
 * Saves what a form holds without a button: `later()` at each change, and
 * `save` runs once typing pauses. What still waits is saved at once by
 * `flush()` (a field left), when the form goes away, and when the page is
 * hidden: a tab closed or a phone put down.
 */
export function useAutosave(save: () => void) {
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  // The save of the last render: it reads what is typed now, not when the timer started.
  const latest = useRef(save)
  useEffect(() => {
    latest.current = save
  }, [save])

  const flush = useCallback(
    () => {
      if (timer.current === undefined) return
      clearTimeout(timer.current)
      timer.current = undefined
      latest.current()
    },
    // Stryker disable next-line ArrayDeclaration: a stand-in entry never changes either, so it runs the same
    [],
  )

  const later = useCallback(
    () => {
      clearTimeout(timer.current)
      timer.current = setTimeout(flush, AUTOSAVE_MS)
    },
    // Stryker disable next-line ArrayDeclaration: `flush` never changes, so [] runs the same
    [flush],
  )

  useEffect(
    () => {
      const onHide = () => {
        if (document.visibilityState === 'hidden') flush()
      }
      document.addEventListener('visibilitychange', onHide)
      return () => {
        document.removeEventListener('visibilitychange', onHide)
        flush()
      }
    },
    // Stryker disable next-line ArrayDeclaration: `flush` never changes, so [] runs the same
    [flush],
  )

  return { later, flush }
}

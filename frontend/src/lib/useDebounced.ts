import { useEffect, useState } from 'react'

/** `value`, once it has stopped changing for `ms`: one request per pause, not per keystroke. */
export function useDebounced<T>(value: T, ms: number): T {
  const [late, setLate] = useState(value)
  useEffect(() => {
    const timer = setTimeout(() => setLate(value), ms)
    return () => clearTimeout(timer)
  }, [value, ms])
  return late
}

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'

/** Within this many pixels of the end, the reader counts as « at the bottom ». */
const NEAR = 80

/**
 * Keeps a scrolling conversation pinned to its end while the assistant writes.
 *
 * The answer grows between renders too — a chart measuring itself, a photo
 * loading, the thinking line folding away — so the content's size is watched,
 * not only React's renders. Scrolling up lets go: the reader is reading back
 * and the text must not be pulled from under them. Coming back down to the end,
 * or sending a new message (`followKey` changes), takes it up again.
 */
export function useStickToBottom(followKey: unknown) {
  const scroller = useRef<HTMLDivElement>(null)
  const content = useRef<HTMLDivElement>(null)
  const following = useRef(true)
  const lastTop = useRef(0)
  const [atBottom, setAtBottom] = useState(true)

  /** Jumps to the end if still following. Setting scrollTop fires `onScroll`. */
  const pin = useCallback(() => {
    const el = scroller.current
    if (el && following.current) el.scrollTop = el.scrollHeight
  }, [])

  const onScroll = useCallback(() => {
    const el = scroller.current
    if (!el) return
    const gap = el.scrollHeight - el.scrollTop - el.clientHeight
    // At the very end — reached, or clamped there by content that shrank.
    if (gap <= 2) following.current = true
    // Upwards: the reader is reading back.
    else if (el.scrollTop < lastTop.current) following.current = false
    // Downwards, close enough to the end: follow again.
    else if (gap < NEAR) following.current = true
    lastTop.current = el.scrollTop
    setAtBottom(gap < NEAR)
  }, [])

  // A new message sent, or another conversation opened: follow from the end.
  useLayoutEffect(() => {
    following.current = true
    pin()
  }, [followKey, pin])

  // After every render: the streamed text has grown.
  useLayoutEffect(pin)

  // Between renders: whatever changes the content's or the viewport's height.
  useEffect(() => {
    const el = scroller.current
    const inner = content.current
    if (!el || !inner || typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(() => {
      if (following.current) pin()
      else setAtBottom(el.scrollHeight - el.scrollTop - el.clientHeight < NEAR)
    })
    ro.observe(el)
    ro.observe(inner)
    return () => ro.disconnect()
  }, [pin])

  /** « Aller en bas »: back to the end, and following again. */
  const toBottom = useCallback(() => {
    const el = scroller.current
    if (!el) return
    following.current = true
    if (typeof el.scrollTo === 'function') el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' })
    else el.scrollTop = el.scrollHeight
  }, [])

  return { scroller, content, onScroll, atBottom, toBottom }
}

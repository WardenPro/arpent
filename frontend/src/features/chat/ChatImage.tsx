import { useState } from 'react'
import type { ComponentProps } from 'react'
import { chatImageSrc } from './imageSrc'

/** An image in an assistant answer: proxied, or its alt text if refused. */
export function ChatImage({ src, alt }: ComponentProps<'img'>) {
  const [failed, setFailed] = useState(false)
  const proxied = chatImageSrc(typeof src === 'string' ? src : undefined)
  if (!proxied || failed) return alt ? <span>{alt}</span> : null
  return (
    <img
      src={proxied}
      alt={alt ?? ''}
      loading="lazy"
      referrerPolicy="no-referrer"
      onError={() => setFailed(true)}
      className="max-h-64 rounded"
    />
  )
}

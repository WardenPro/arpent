import { House } from 'lucide-react'
import { useState } from 'react'
import { placeholderBackground } from '../lib/placeholder'

/**
 * Stand-in photos, in the look of the demo world's (`e2e/demo_world.py`): a
 * vertical two-tone gradient from a colour derived from the listing's seed down
 * to a dark floor. A listing with no photo, or whose photo fails to load, gets
 * one, so a grid never shows a broken image, and each listing keeps its colour.
 */

/**
 * A stand-in photo that fills the frame its classes give it (4:3 when unsized).
 * `label` is its accessible name; `''` makes it decorative, as `alt=""` does for
 * a photo. A span, so it is valid inside a button or a link.
 */
export function PlaceholderPhoto({
  seed,
  className = '',
  label = 'Pas de photo',
}: {
  seed: string
  className?: string
  label?: string
}) {
  const decorative = label === ''
  return (
    <span
      role={decorative ? undefined : 'img'}
      aria-label={decorative ? undefined : label}
      aria-hidden={decorative || undefined}
      className={`flex aspect-[4/3] items-center justify-center ${className}`}
      style={{ background: placeholderBackground(seed) }}
    >
      <House aria-hidden className="h-auto w-2/5 max-w-7 shrink-0 text-white/40" />
    </span>
  )
}

/**
 * An `<img>` that swaps to a `PlaceholderPhoto` when it fails (offline, a proxy
 * error, a photo gone). Each `src` gets its own attempt: coming back to a photo
 * that failed earlier tries it again.
 */
export function SafePhoto(props: {
  src: string
  alt: string
  seed: string
  className?: string
  loading?: 'lazy' | 'eager'
}) {
  return <PhotoAttempt key={props.src} {...props} />
}

function PhotoAttempt({
  src,
  alt,
  seed,
  className = '',
  loading,
}: {
  src: string
  alt: string
  seed: string
  className?: string
  loading?: 'lazy' | 'eager'
}) {
  // Keyed by `src` in SafePhoto, so this state starts afresh for every photo.
  const [failed, setFailed] = useState(false)
  if (failed) return <PlaceholderPhoto seed={seed} className={className} label={alt} />
  return (
    <img
      src={src}
      alt={alt}
      loading={loading}
      decoding="async"
      className={className}
      onError={() => setFailed(true)}
    />
  )
}

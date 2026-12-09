import { imageUrl } from '../../api/client'
import { PlaceholderPhoto, SafePhoto } from '../../components/PlaceholderPhoto'

/**
 * One large photo and three small ones, the last with « +N » when the ad has
 * more (capture 3). An ad with no photo (scraped before photos were stored) gets
 * a stand-in, and so does a photo that fails to load: never a broken image.
 * `seed` (the listing id) colours the stand-ins; each photo gets its own.
 */
export function PhotoMosaic({
  images,
  title,
  seed,
}: {
  images: string[]
  title?: string | null
  seed?: string
}) {
  const base = seed || title || 'annonce'
  if (images.length === 0) {
    return <PlaceholderPhoto seed={base} className="h-full w-full" />
  }
  const [main = '', ...rest] = images
  const small = rest.slice(0, 3)
  const more = images.length - 1 - small.length
  return (
    // minmax(0, 1fr) rows: a plain 1fr row grows to the photo's natural height
    // and pushes the mosaic out of its fixed frame.
    <div
      className={`grid h-full gap-0.5 overflow-hidden ${small.length ? 'grid-cols-3' : 'grid-cols-1'}`}
      style={{ gridTemplateRows: 'minmax(0, 1fr)' }}
    >
      <Photo
        url={main}
        alt={title ?? ''}
        seed={`${base}-0`}
        className={small.length ? 'col-span-2' : ''}
      />
      {small.length > 0 && (
        <div
          className="grid min-h-0 gap-0.5"
          style={{ gridTemplateRows: `repeat(${small.length}, minmax(0, 1fr))` }}
        >
          {small.map((url, i) => (
            <div key={url} className="relative min-h-0">
              <Photo url={url} alt="" seed={`${base}-${i + 1}`} className="h-full" />
              {i === small.length - 1 && more > 0 && (
                <span className="absolute inset-0 flex items-center justify-center bg-black/55 text-sm font-semibold text-white">
                  +{more}
                </span>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

function Photo({
  url,
  alt,
  seed,
  className = '',
}: {
  url: string
  alt: string
  seed: string
  className?: string
}) {
  return (
    <SafePhoto
      src={imageUrl(url)}
      alt={alt}
      seed={seed}
      loading="lazy"
      className={`h-full w-full min-w-0 bg-panel-hover object-cover ${className}`}
    />
  )
}

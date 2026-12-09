import { ImageOff } from 'lucide-react'
import { imageUrl } from '../../api/client'

/**
 * One large photo and three small ones, the last with « +N » when the ad has
 * more (capture 3). Ads scraped before photos were stored have none and get a
 * neutral tile rather than a broken image.
 */
export function PhotoMosaic({ images, title }: { images: string[]; title?: string | null }) {
  if (images.length === 0) {
    return (
      <div className="flex h-full items-center justify-center bg-panel-hover text-muted">
        <ImageOff size={28} aria-hidden />
        <span className="sr-only">Pas de photo</span>
      </div>
    )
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
      <Photo url={main} alt={title ?? ''} className={small.length ? 'col-span-2' : ''} />
      {small.length > 0 && (
        <div
          className="grid min-h-0 gap-0.5"
          style={{ gridTemplateRows: `repeat(${small.length}, minmax(0, 1fr))` }}
        >
          {small.map((url, i) => (
            <div key={url} className="relative min-h-0">
              <Photo url={url} alt="" className="h-full" />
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

function Photo({ url, alt, className = '' }: { url: string; alt: string; className?: string }) {
  return (
    <img
      src={imageUrl(url)}
      alt={alt}
      loading="lazy"
      decoding="async"
      className={`h-full w-full min-w-0 bg-panel-hover object-cover ${className}`}
    />
  )
}

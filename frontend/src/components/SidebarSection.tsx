import { ChevronDown } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { Skeleton, SkeletonGroup } from './Skeleton'

type Shape = 'thumb' | 'avatar' | 'line'

interface Props {
  title: string
  action?: ReactNode
  /** The list is still on its way: placeholder rows stand in for it. */
  loading?: boolean
  /** The rows to draw while loading, as the list itself draws them. */
  rows?: Shape
  children: ReactNode
}

/** A collapsible block ("Chats récents ⌄", "Favoris ⌄  Tout voir"). */
export function SidebarSection({ title, action, loading = false, rows = 'line', children }: Props) {
  const [open, setOpen] = useState(true)
  return (
    <section className="mt-4 md:mt-5">
      <div className="flex items-center justify-between px-2 text-xs text-muted">
        <button
          type="button"
          onClick={() => setOpen(!open)}
          aria-expanded={open}
          className="-my-1.5 flex items-center gap-1 py-1.5 hover:text-fg"
        >
          {title}
          <ChevronDown size={12} className={open ? '' : '-rotate-90'} />
        </button>
        {action}
      </div>
      {open && (
        <div className="mt-1.5">
          {loading ? (
            <RowsSkeleton shape={rows} label={`Chargement : ${title.toLowerCase()}`} />
          ) : (
            children
          )}
        </div>
      )}
    </section>
  )
}

export function EmptyHint({ children }: { children: ReactNode }) {
  return <p className="px-2 py-1 text-xs text-muted">{children}</p>
}

/** Three rows drawn as the sidebar lists draw them: a thumbnail and two lines, an avatar and a line, or one line. */
function RowsSkeleton({ shape, label }: { shape: Shape; label: string }) {
  return (
    <SkeletonGroup label={label} className="flex flex-col gap-0.5">
      {[0, 1, 2].map((i) => (
        <RowSkeleton key={i} shape={shape} />
      ))}
    </SkeletonGroup>
  )
}

function RowSkeleton({ shape }: { shape: Shape }) {
  if (shape === 'thumb')
    return (
      <div className="flex items-center gap-2 px-2 py-1">
        <Skeleton className="size-8 shrink-0" />
        <div className="min-w-0 flex-1 space-y-2">
          <Skeleton className="h-3 w-1/3" />
          <Skeleton className="h-3 w-3/4" />
        </div>
      </div>
    )
  if (shape === 'avatar')
    return (
      <div className="flex h-7 items-center gap-2 px-2">
        <span aria-hidden className="size-5 shrink-0 rounded-full bg-panel-hover" />
        <Skeleton className="h-3.5 w-3/5" />
      </div>
    )
  return (
    <div className="flex h-7 items-center px-2">
      <Skeleton className="h-3.5 w-4/5" />
    </div>
  )
}

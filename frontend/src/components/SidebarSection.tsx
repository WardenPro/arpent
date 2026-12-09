import { ChevronDown } from 'lucide-react'
import { useState, type ReactNode } from 'react'

interface Props {
  title: string
  action?: ReactNode
  children: ReactNode
}

/** A collapsible block ("Chats récents ⌄", "Favoris ⌄  Tout voir"). */
export function SidebarSection({ title, action, children }: Props) {
  const [open, setOpen] = useState(true)
  return (
    <section className="mt-5">
      <div className="flex items-center justify-between px-2 text-xs text-muted">
        <button
          type="button"
          onClick={() => setOpen(!open)}
          aria-expanded={open}
          className="flex items-center gap-1 hover:text-fg"
        >
          {title}
          <ChevronDown size={12} className={open ? '' : '-rotate-90'} />
        </button>
        {action}
      </div>
      {open && <div className="mt-1.5">{children}</div>}
    </section>
  )
}

export function EmptyHint({ children }: { children: ReactNode }) {
  return <p className="px-2 py-1 text-xs text-muted">{children}</p>
}

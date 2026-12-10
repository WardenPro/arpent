import { NavLink } from 'react-router'
import type { NavItem } from '../lib/nav'

export function NavEntry({ item, badge }: { item: NavItem; badge?: number }) {
  const Icon = item.icon
  return (
    <NavLink
      to={item.to}
      end={item.to === '/'}
      className={({ isActive }) =>
        `flex items-center gap-2.5 rounded-md px-2 py-2 text-sm md:py-1.5 ${
          isActive ? 'bg-panel-hover text-fg' : 'text-fg/85 hover:bg-panel-hover'
        }`
      }
    >
      <Icon size={15} className="shrink-0 text-muted" />
      <span className="flex-1">{item.label}</span>
      {badge ? (
        <span className="text-xs font-medium text-accent-fg">
          {badge}
          <span className="sr-only"> non lues</span>
        </span>
      ) : null}
    </NavLink>
  )
}

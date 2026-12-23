import type { ComponentProps } from 'react'

/**
 * Every dropdown of the site; ESLint refuses a bare one elsewhere. Its look, closed and
 * open, is `.dropdown` in styles.css: as wide as what is chosen, a rounded list in the
 * site's colours. Underneath it stays the browser's own `<select>`: its keys, its label,
 * its form value, and on a browser that cannot restyle the open list, its own list.
 */
export function Select({ className = '', ...props }: ComponentProps<'select'>) {
  return <select {...props} className={`dropdown ${className}`} />
}

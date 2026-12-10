/** Below Tailwind's `md` breakpoint: the phone layout, where the rail is a drawer. */
export function narrowScreen(): boolean {
  return typeof window.matchMedia === 'function' && window.matchMedia('(max-width: 767px)').matches
}

/** Room for two panes side by side: the split view opens by itself only there. */
export function wideScreen(): boolean {
  return typeof window.matchMedia === 'function' && window.matchMedia('(min-width: 1024px)').matches
}

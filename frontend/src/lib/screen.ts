/** Below Tailwind's `md` breakpoint: the phone layout, where the rail is a drawer. */
export function narrowScreen(): boolean {
  return typeof window.matchMedia === 'function' && window.matchMedia('(max-width: 767px)').matches
}

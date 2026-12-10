export type Theme = 'dark' | 'light'

const KEY = 'arpent.theme'

/** The stored choice, else dark — the captures' look is the default. */
export function readTheme(storage: Pick<Storage, 'getItem'> = localStorage): Theme {
  return storage.getItem(KEY) === 'light' ? 'light' : 'dark'
}

export function applyTheme(
  theme: Theme,
  root: HTMLElement = document.documentElement,
  storage: Pick<Storage, 'setItem'> = localStorage,
): void {
  root.classList.toggle('dark', theme === 'dark')
  root.classList.toggle('light', theme === 'light')
  storage.setItem(KEY, theme)
}

export function nextTheme(theme: Theme): Theme {
  return theme === 'dark' ? 'light' : 'dark'
}

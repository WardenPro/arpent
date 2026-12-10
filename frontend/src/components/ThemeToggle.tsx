import { Moon, Sun } from 'lucide-react'
import { useState } from 'react'
import { applyTheme, nextTheme, readTheme, type Theme } from '../lib/theme'

export function ThemeToggle() {
  const [theme, setTheme] = useState<Theme>(readTheme)
  const toggle = () => {
    const next = nextTheme(theme)
    applyTheme(next)
    setTheme(next)
  }
  const label = theme === 'dark' ? 'Passer en thème clair' : 'Passer en thème sombre'
  return (
    <button
      type="button"
      onClick={toggle}
      aria-label={label}
      title={label}
      className="rounded-md p-2 text-muted hover:bg-panel-hover hover:text-fg md:p-1.5"
    >
      {theme === 'dark' ? <Moon size={16} /> : <Sun size={16} />}
    </button>
  )
}

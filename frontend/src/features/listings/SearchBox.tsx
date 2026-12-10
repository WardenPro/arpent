import { ArrowUp, Loader2, Mic, Search, Square } from 'lucide-react'
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { listen, speechSupported } from '../../lib/speech'

interface Props {
  onSearch: (text: string) => Promise<void> | void
  placeholder?: string
  /**
   * `floating`: the white rounded card over the explorer's map, with a round
   * send button, and `footer` under the field (the « 📍 Bordeaux ✕ » line).
   */
  variant?: 'inline' | 'floating'
  footer?: ReactNode
}

/**
 * « Ville, type de bien, mot-clé… » with the orange mic of capture 3. The
 * text goes to `/api/v1/listings/parse` (rules, no LLM) and comes back as
 * filters; a settled dictation searches straight away, as if typed + Enter.
 */
export function SearchBox({
  onSearch,
  placeholder = 'Ville, type de bien, mot-clé… (« appartement vue mer à La Ciotat »)',
  variant = 'inline',
  footer,
}: Props) {
  const floating = variant === 'floating'
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [listening, setListening] = useState(false)
  const [micError, setMicError] = useState<string | null>(null)
  const stopRef = useRef<(() => void) | null>(null)

  useEffect(() => () => stopRef.current?.(), [])

  const run = async (value: string) => {
    if (!value.trim()) return
    setBusy(true)
    try {
      await onSearch(value.trim())
      setText('')
    } finally {
      setBusy(false)
    }
  }

  const submit = (e: FormEvent) => {
    e.preventDefault()
    void run(text)
  }

  const toggleMic = () => {
    if (listening) {
      stopRef.current?.()
      return
    }
    setMicError(null)
    setListening(true)
    stopRef.current = listen({
      onText: (t, final) => {
        setText(t)
        if (final) void run(t)
      },
      onEnd: () => setListening(false),
      onError: (code) =>
        setMicError(
          code === 'not-allowed' ? 'Micro refusé par le navigateur' : 'Micro indisponible',
        ),
    })
  }

  return (
    <form
      role="search"
      onSubmit={submit}
      className={
        floating
          ? 'flex flex-col rounded-2xl border border-line bg-bg shadow-lg focus-within:border-muted'
          : 'flex flex-col gap-1'
      }
    >
      <div
        className={
          floating
            ? 'flex items-center gap-2 px-3 py-1.5'
            : 'flex items-center gap-2 rounded-xl border border-line bg-panel px-3 py-2 focus-within:border-muted'
        }
      >
        {busy ? (
          <Loader2 size={18} className="animate-spin text-muted" aria-hidden />
        ) : (
          <Search size={18} className="text-muted" aria-hidden />
        )}
        <input
          type="search"
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder={placeholder}
          aria-label="Rechercher des annonces"
          maxLength={300}
          className="-my-2.5 min-w-0 flex-1 bg-transparent py-2.5 text-sm outline-none placeholder:text-muted"
        />
        {speechSupported() && (
          <button
            type="button"
            onClick={toggleMic}
            aria-pressed={listening}
            aria-label={listening ? 'Arrêter la dictée' : 'Dicter la recherche'}
            className={`rounded-full p-2 text-white ${listening ? 'animate-pulse bg-accent-hover' : 'bg-accent hover:bg-accent-hover'}`}
          >
            {listening ? <Square size={14} /> : <Mic size={14} />}
          </button>
        )}
        {floating && (
          <button
            type="submit"
            disabled={busy}
            aria-label="Lancer la recherche"
            className="grid size-8 shrink-0 place-items-center rounded-full bg-accent-strong text-white hover:bg-accent-hover disabled:opacity-60"
          >
            <ArrowUp size={16} />
          </button>
        )}
      </div>
      {footer}
      {micError && (
        <p role="alert" className={`text-xs text-accent-fg ${floating ? 'px-3 pb-2' : 'px-1'}`}>
          {micError}
        </p>
      )}
    </form>
  )
}

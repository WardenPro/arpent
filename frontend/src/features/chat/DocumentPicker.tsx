import { FileText, Image as ImageIcon, Plus, Upload } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { DocumentRef } from '../../api/client'
import { useDocuments } from '../../api/documents'
import { useLocked } from '../../api/plan'
import { Paywall } from '../../components/Paywall'
import { isImage, readability } from '../documents/format'
import { IMAGE_TYPES, toRef, useUploadForChat } from './images'

export const MAX_ATTACHED = 3

interface Props {
  attached: DocumentRef[]
  onAttach: (doc: DocumentRef) => void
}

/** The composer's « + »: join one of your documents, or send a new PDF or image. */
export function DocumentPicker({ attached, onAttach }: Props) {
  const [open, setOpen] = useState(false)
  const locked = useLocked()
  const docs = useDocuments({ enabled: open && !locked })
  const upload = useUploadForChat()
  const input = useRef<HTMLInputElement>(null)
  const root = useRef<HTMLDivElement>(null)
  const toggle = useRef<HTMLButtonElement>(null)
  const full = attached.length >= MAX_ATTACHED
  const choices = (docs.data ?? []).filter(
    (d) => readability(d).ok && !attached.some((a) => a.id === d.id),
  )
  const pick = (doc: DocumentRef) => {
    onAttach(doc)
    setOpen(false)
  }
  // The menu closes as soon as you press or focus anywhere else (the message
  // field, the thread…), and on Escape, which hands focus back to the « + ».
  useEffect(() => {
    if (!open) return
    const outside = (e: Event) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false)
    }
    const escape = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      setOpen(false)
      toggle.current?.focus()
    }
    document.addEventListener('pointerdown', outside)
    document.addEventListener('focusin', outside)
    document.addEventListener('keydown', escape)
    return () => {
      document.removeEventListener('pointerdown', outside)
      document.removeEventListener('focusin', outside)
      document.removeEventListener('keydown', escape)
    }
  }, [open])
  const send = (file: File | undefined) => {
    if (file) upload.mutate(file, { onSuccess: (doc) => readability(doc).ok && pick(toRef(doc)) })
  }

  return (
    <div ref={root} className="relative">
      <button
        ref={toggle}
        type="button"
        onClick={() => setOpen((o) => !o)}
        disabled={full}
        aria-label="Joindre un document"
        aria-expanded={open}
        title={full ? `${MAX_ATTACHED} documents au plus par message` : undefined}
        className="rounded-full p-2 text-muted hover:bg-panel-hover hover:text-fg disabled:opacity-40"
      >
        <Plus size={16} />
      </button>
      {open && locked && (
        <div className="absolute bottom-full left-0 z-20 mb-2 w-72 text-left shadow-lg">
          <Paywall title="Joindre un document">
            Compromis, diagnostics, offre de prêt : l’assistant les lit et en tire les chiffres et
            les risques. Réservé aux abonnés.
          </Paywall>
        </div>
      )}
      {open && !locked && (
        <div className="absolute bottom-full left-0 z-20 mb-2 w-72 rounded-xl border border-line bg-panel p-1.5 shadow-lg">
          <p className="px-2 py-1 text-xs font-semibold text-muted">Joindre un document</p>
          <ul aria-label="Vos documents">
            {choices.map((d) => {
              const Icon = isImage(d) ? ImageIcon : FileText
              return (
                <li key={d.id}>
                  <button
                    type="button"
                    onClick={() => pick(toRef(d))}
                    className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm hover:bg-panel-hover"
                  >
                    <Icon size={14} aria-hidden="true" className="shrink-0 text-muted" />
                    <span className="truncate">{d.name}</span>
                  </button>
                </li>
              )
            })}
          </ul>
          {docs.isSuccess && choices.length === 0 && (
            <p className="px-2 py-1 text-xs text-muted">Aucun autre document lisible.</p>
          )}
          <button
            type="button"
            disabled={upload.isPending}
            onClick={() => input.current?.click()}
            className="mt-1 flex w-full items-center gap-2 rounded-md border-t border-line px-2 py-1.5 text-left text-sm hover:bg-panel-hover"
          >
            <Upload size={14} aria-hidden="true" className="text-muted" />
            {upload.isPending ? 'Envoi du fichier…' : 'Envoyer un PDF ou une image…'}
          </button>
          {upload.data && !readability(upload.data).ok && (
            <p role="alert" className="px-2 py-1 text-xs text-accent-fg">
              {upload.data.name} : {readability(upload.data).text}
            </p>
          )}
          {upload.error && (
            <p role="alert" className="px-2 py-1 text-xs text-accent-fg">
              {upload.error.message}
            </p>
          )}
          <input
            ref={input}
            type="file"
            accept={['application/pdf', '.pdf', ...IMAGE_TYPES].join(',')}
            hidden
            aria-label="Choisir un PDF ou une image à joindre"
            onChange={(e) => {
              send(e.target.files?.[0])
              e.target.value = ''
            }}
          />
        </div>
      )}
    </div>
  )
}

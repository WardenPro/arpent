import { ArrowUp, FileText, Mic, Square, X } from 'lucide-react'
import {
  useEffect,
  useRef,
  useState,
  type ClipboardEvent,
  type DragEvent,
  type FormEvent,
  type KeyboardEvent,
} from 'react'
import { fileUrl } from '../../api/documents'
import type { DocumentRef, ModelOut } from '../../api/client'
import { readDraft, writeDraft } from '../../lib/drafts'
import { listen, speechSupported } from '../../lib/speech'
import { readability } from '../documents/format'
import { DocumentPicker, MAX_ATTACHED } from './DocumentPicker'
import { isImageFile, toRef, useUploadForChat } from './images'
import { optionLabel } from './prices'

/** The specialists' model of a conversation whose agent consults them (the general agent). */
export interface SpecialistsChoice {
  /** The chosen model's id, or '' for the default. */
  value: string
  /** What the default is, in words: « Comme l’agent général », or the file's model. */
  defaultLabel: string
  onChange: (id: string) => void
}

interface Props {
  onSend: (text: string) => void
  /** Documents joined to the next message, kept by the page (`?document=`). */
  attached: DocumentRef[]
  onAttached: (docs: DocumentRef[]) => void
  busy: boolean
  /** Given while an answer is being written: the send button becomes « Arrêter ». */
  onStop?: () => void
  /** Where the draft is kept (`lib/drafts`): one per conversation. */
  draftKey: string
  models: ModelOut[]
  model: string | null
  onModel: (id: string) => void
  specialists?: SpecialistsChoice
  placeholder?: string
}

/** Pasted or dropped files: images and PDFs, joined as « + » would. */
function useDroppedFiles(attached: DocumentRef[], onAttached: (docs: DocumentRef[]) => void) {
  const upload = useUploadForChat()
  const [error, setError] = useState<string | null>(null)
  const take = async (files: File[]) => {
    const wanted = files.filter((f) => isImageFile(f) || f.type === 'application/pdf')
    if (!wanted.length) return false
    const room = MAX_ATTACHED - attached.length
    setError(room < wanted.length ? `${MAX_ATTACHED} documents au plus par message` : null)
    const joined: DocumentRef[] = []
    for (const file of wanted.slice(0, Math.max(room, 0))) {
      try {
        const doc = await upload.mutateAsync(file)
        const state = readability(doc)
        if (state.ok) joined.push(toRef(doc))
        else setError(`${doc.name} : ${state.text}`)
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e))
      }
    }
    if (joined.length) onAttached([...attached, ...joined])
    return true
  }
  return { take, sending: upload.isPending, error }
}

/** « Répondre à Assistant… » with the model picker (« Rapide ») and the mic. */
export function Composer(props: Props) {
  const { onSend, busy, models, model, onModel, placeholder, attached, onAttached } = props
  const { specialists, onStop, draftKey } = props
  const [text, setShown] = useState(() => readDraft(draftKey))
  // Another conversation: its own draft, read while rendering rather than after.
  const [shownKey, setShownKey] = useState(draftKey)
  if (shownKey !== draftKey) {
    setShownKey(draftKey)
    setShown(readDraft(draftKey))
  }
  const setText = (value: string) => {
    setShown(value)
    writeDraft(draftKey, value)
  }
  const dropped = useDroppedFiles(attached, onAttached)
  const [dragging, setDragging] = useState(false)
  // A screenshot pasted from the clipboard joins the message, like « + ».
  const onPaste = (e: ClipboardEvent<HTMLTextAreaElement>) => {
    const files = Array.from(e.clipboardData.files)
    if (files.some(isImageFile)) {
      e.preventDefault()
      void dropped.take(files)
    }
  }
  const onDrop = (e: DragEvent<HTMLFormElement>) => {
    e.preventDefault()
    setDragging(false)
    void dropped.take(Array.from(e.dataTransfer.files))
  }
  const onDragOver = (e: DragEvent<HTMLFormElement>) => {
    if (!e.dataTransfer.types.includes('Files')) return
    e.preventDefault()
    setDragging(true)
  }
  const chosen = models.find((m) => m.id === model)
  const unseen = attached.some((d) => d.image) && chosen && !chosen.vision ? chosen : null
  const [listening, setListening] = useState(false)
  const stop = useRef<(() => void) | null>(null)
  useEffect(() => () => stop.current?.(), [])

  const send = () => {
    const value = text.trim()
    if (!value || busy) return
    onSend(value)
    setText('')
  }
  const submit = (e: FormEvent) => {
    e.preventDefault()
    send()
  }
  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault()
      send()
    }
  }
  const toggleMic = () => {
    if (listening) return stop.current?.()
    setListening(true)
    stop.current = listen({ onText: (t) => setText(t), onEnd: () => setListening(false) })
  }

  return (
    <form
      onSubmit={submit}
      onDrop={onDrop}
      onDragOver={onDragOver}
      onDragLeave={() => setDragging(false)}
      className={`mosaic-warm rounded-2xl border p-2 focus-within:border-accent md:p-3 ${
        dragging ? 'border-accent' : 'border-line'
      }`}
    >
      {attached.length > 0 && (
        <ul aria-label="Documents joints" className="flex flex-wrap gap-1.5 px-1 pb-1">
          {attached.map((d) => (
            <li
              key={d.id}
              className="flex items-center gap-1 rounded-md border border-line px-2 py-0.5 text-xs"
            >
              {d.image ? (
                <img
                  src={fileUrl(d.id)}
                  alt=""
                  className="size-8 rounded object-cover"
                  data-testid="vignette"
                />
              ) : (
                <FileText size={12} aria-hidden="true" className="text-muted" />
              )}
              <span className="max-w-48 truncate">{d.name}</span>
              <button
                type="button"
                onClick={() => onAttached(attached.filter((a) => a.id !== d.id))}
                aria-label={`Retirer ${d.name}`}
                className="rounded text-muted hover:text-fg"
              >
                <X size={12} />
              </button>
            </li>
          ))}
        </ul>
      )}
      {dropped.sending && (
        <p role="status" className="px-2 pb-1 text-xs text-muted">
          Envoi du fichier…
        </p>
      )}
      {dropped.error && (
        <p role="alert" className="px-2 pb-1 text-xs text-accent-fg">
          {dropped.error}
        </p>
      )}
      {unseen && (
        <p role="note" className="px-2 pb-1 text-xs text-accent-fg">
          « {unseen.label} » ne lit pas les images : choisissez un modèle qui les lit, ou elle ne
          lui sera pas transmise.
        </p>
      )}
      <textarea
        value={text}
        onPaste={onPaste}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={onKey}
        rows={2}
        maxLength={4000}
        aria-label="Votre message"
        placeholder={placeholder ?? 'Répondre à Assistant…'}
        className="block w-full resize-none bg-transparent px-2 py-1 text-sm outline-none placeholder:text-muted"
      />
      <div className="mt-1 flex items-center justify-end gap-1.5">
        <div className="mr-auto">
          <DocumentPicker attached={attached} onAttach={(d) => onAttached([...attached, d])} />
        </div>
        {models.length > 1 && (
          <select
            aria-label="Modèle"
            value={model ?? ''}
            onChange={(e) => onModel(e.target.value)}
            className="rounded-md bg-transparent px-1.5 py-1 text-xs text-muted hover:text-fg"
          >
            {models.map((m) => (
              <option key={m.id} value={m.id}>
                {optionLabel(m, true)}
              </option>
            ))}
          </select>
        )}
        {specialists && models.length > 1 && (
          <select
            aria-label="Modèle des spécialistes"
            title="Modèle des spécialistes : « $ » moins cher, « $$$ » plus cher"
            value={specialists.value}
            onChange={(e) => specialists.onChange(e.target.value)}
            className="rounded-md bg-transparent px-1.5 py-1 text-xs text-muted hover:text-fg"
          >
            <option value="">{specialists.defaultLabel}</option>
            {models.map((m) => (
              <option key={m.id} value={m.id}>
                {optionLabel(m, true)}
              </option>
            ))}
          </select>
        )}
        {models.length === 1 && (
          <span className="px-1.5 text-xs text-muted">{models[0]?.label}</span>
        )}
        {speechSupported() && (
          <button
            type="button"
            onClick={toggleMic}
            aria-label={listening ? 'Arrêter la dictée' : 'Dicter'}
            aria-pressed={listening}
            className="rounded-full p-2 text-muted hover:bg-panel-hover hover:text-fg"
          >
            {listening ? <Square size={16} /> : <Mic size={16} />}
          </button>
        )}
        {onStop ? (
          <button
            type="button"
            onClick={onStop}
            aria-label="Arrêter la réponse"
            title="Arrêter la réponse"
            className="rounded-full bg-fg p-2 text-bg hover:opacity-80"
          >
            <Square size={16} fill="currentColor" />
          </button>
        ) : (
          <button
            type="submit"
            disabled={busy || !text.trim()}
            aria-label="Envoyer"
            className="rounded-full bg-accent-strong p-2 text-white hover:bg-accent-hover disabled:opacity-40"
          >
            <ArrowUp size={16} />
          </button>
        )}
      </div>
    </form>
  )
}

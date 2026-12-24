import {
  Brain,
  Download,
  FileText,
  Image as ImageIcon,
  MessageSquare,
  Pencil,
  Trash2,
  Upload,
} from 'lucide-react'
import { useRef, useState, type DragEvent } from 'react'
import { Link } from 'react-router'
import type { DocumentCategory, DocumentOut } from '../../api/client'
import {
  fileUrl,
  useDeleteDocument,
  useDocuments,
  useUpdateDocument,
  useUploadDocument,
} from '../../api/documents'
import { useLocked } from '../../api/plan'
import { Paywall } from '../../components/Paywall'
import { Select } from '../../components/Select'
import { Skeleton, SkeletonGroup } from '../../components/Skeleton'
import { CATEGORIES, formatSize, isImage, memorySummary, readability } from './format'
import { ProfileEditor } from './ProfileEditor'

const DATE = new Intl.DateTimeFormat('fr-FR', { dateStyle: 'medium' })
const icon = 'rounded-md p-1.5 text-muted hover:bg-panel-hover hover:text-fg'

/** The person's own words on a document, edited in place. */
function NoteEditor({ doc, onDone }: { doc: DocumentOut; onDone: () => void }) {
  const update = useUpdateDocument()
  const [value, setValue] = useState(doc.note)
  const save = () => {
    if (value.trim() !== doc.note) update.mutate({ id: doc.id, note: value })
    onDone()
  }
  return (
    <input
      autoFocus
      maxLength={200}
      value={value}
      onChange={(e) => setValue(e.target.value)}
      onBlur={save}
      onKeyDown={(e) => {
        if (e.key === 'Enter') save()
        if (e.key === 'Escape') onDone()
      }}
      aria-label={`Note sur ${doc.name}`}
      placeholder="Ex. bulletin de mars, mon conjoint"
      className="mt-1 w-full rounded-md border border-line bg-bg px-2 py-1 text-xs outline-none focus:border-accent"
    />
  )
}

function DocumentRow({ doc }: { doc: DocumentOut }) {
  const remove = useDeleteDocument()
  const update = useUpdateDocument()
  const [editing, setEditing] = useState(false)
  const locked = useLocked()
  const state = readability(doc)
  const image = isImage(doc)
  const Icon = image ? ImageIcon : FileText
  return (
    <li className="flex flex-wrap items-center gap-3 px-4 py-3">
      <Icon size={18} aria-hidden="true" className="shrink-0 text-muted" />
      <div className="min-w-0 flex-1">
        <p className="truncate text-sm font-medium">{doc.name}</p>
        <p className={`text-xs ${state.ok ? 'text-muted' : 'text-accent-fg'}`}>
          {state.text} · {formatSize(doc.size)} · {DATE.format(new Date(doc.created_at * 1000))}
        </p>
        {editing ? (
          <NoteEditor doc={doc} onDone={() => setEditing(false)} />
        ) : (
          doc.note && <p className="mt-0.5 truncate text-xs italic text-muted">{doc.note}</p>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-1">
        <button
          type="button"
          role="switch"
          aria-checked={doc.memory}
          disabled={image || ((locked || !state.ok) && !doc.memory)}
          onClick={() => update.mutate({ id: doc.id, memory: !doc.memory })}
          title={
            image
              ? 'Une image ne se met pas en mémoire : seuls les PDF y vont'
              : 'En mémoire : l’assistant le connaît dans toutes vos conversations'
          }
          className="inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-xs text-muted hover:bg-panel-hover disabled:opacity-40 aria-checked:text-fg"
        >
          <span
            aria-hidden="true"
            className={`relative h-3.5 w-6 rounded-full transition-colors ${
              doc.memory ? 'bg-accent-strong' : 'bg-line'
            }`}
          >
            <span
              className={`absolute top-0.5 size-2.5 rounded-full bg-white transition-all ${
                doc.memory ? 'left-3' : 'left-0.5'
              }`}
            />
          </span>
          En mémoire<span className="sr-only"> : {doc.name}</span>
        </button>
        <Select
          value={doc.category}
          onChange={(e) =>
            update.mutate({ id: doc.id, category: e.target.value as DocumentCategory })
          }
          aria-label={`Catégorie de ${doc.name}`}
          className="rounded-md border border-line bg-bg px-1.5 py-1 text-xs"
        >
          {CATEGORIES.map((c) => (
            <option key={c.key} value={c.key}>
              {c.label}
            </option>
          ))}
        </Select>
        <button
          type="button"
          onClick={() => setEditing(true)}
          aria-label={`Écrire une note sur ${doc.name}`}
          className={icon}
        >
          <Pencil size={15} />
        </button>
        {state.ok && !locked && (
          <Link
            to={`/chat?document=${doc.id}`}
            aria-label={`Analyser ${doc.name} avec l’assistant`}
            className="inline-flex items-center gap-1.5 rounded-md px-2 py-1.5 text-sm hover:bg-panel-hover"
          >
            <MessageSquare size={14} aria-hidden="true" /> Analyser
          </Link>
        )}
        <a href={fileUrl(doc.id)} download aria-label={`Télécharger ${doc.name}`} className={icon}>
          <Download size={15} />
        </a>
        <button
          type="button"
          onClick={() => {
            if (window.confirm(`Supprimer « ${doc.name} » ?`)) remove.mutate(doc.id)
          }}
          aria-label={`Supprimer ${doc.name}`}
          className={icon}
        >
          <Trash2 size={15} />
        </button>
      </div>
    </li>
  )
}

function useUploads(memory: boolean) {
  const upload = useUploadDocument({ memory })
  const [status, setStatus] = useState<{ error: boolean; text: string } | null>(null)
  const send = async (files: File[]) => {
    for (const file of files) {
      setStatus({ error: false, text: `Lecture de ${file.name}…` })
      try {
        const doc = await upload.mutateAsync(file)
        setStatus({ error: false, text: `${doc.name} : ${readability(doc).text}.` })
      } catch (e) {
        setStatus({ error: true, text: `${file.name} : ${(e as Error).message}` })
        return
      }
    }
  }
  return { send, status, busy: upload.isPending }
}

/** The knowledge base on its way: three rows, drawn as a DocumentRow draws them. */
function DocumentsSkeleton() {
  return (
    <SkeletonGroup
      label="Chargement des documents…"
      className="mt-6 divide-y divide-line rounded-xl border border-line bg-panel"
    >
      {[0, 1, 2].map((i) => (
        <div key={i} className="flex flex-wrap items-center gap-3 px-4 py-3">
          <Skeleton className="size-4.5 shrink-0" />
          <div className="min-w-0 flex-1 space-y-2">
            <Skeleton className="h-3.5 w-1/2" />
            <Skeleton className="h-3 w-2/3" />
          </div>
          <div className="flex flex-wrap items-center gap-1">
            <Skeleton className="h-6 w-24" />
            <Skeleton className="h-6 w-16" />
            <Skeleton className="size-6" />
          </div>
        </div>
      ))}
    </SkeletonGroup>
  )
}

/** One shelf of the knowledge base; absent when empty. */
function Shelf(props: { shelf: string; label: string; hint: string; docs: DocumentOut[] }) {
  const { label, hint, docs } = props
  if (!docs.length) return null
  const id = `shelf-${props.shelf}`
  return (
    <section aria-labelledby={id} className="mt-6">
      <h2 id={id} className="text-sm font-semibold">
        {label} <span className="font-normal text-muted">· {docs.length}</span>
        {hint && <span className="ml-2 text-xs font-normal text-muted">{hint}</span>}
      </h2>
      <ul
        aria-label={label}
        className="mt-2 divide-y divide-line rounded-xl border border-line bg-panel"
      >
        {docs.map((d) => (
          <DocumentRow key={d.id} doc={d} />
        ))}
      </ul>
    </section>
  )
}

/**
 * « Documents » : the person's knowledge base. Every PDF can be analysed in
 * a chat; those kept « en mémoire » are read by the assistant in every
 * conversation (payslips, loan offer, statements…), sorted by category.
 */
export function DocumentsPage() {
  const docs = useDocuments()
  const locked = useLocked()
  const [memory, setMemory] = useState(true)
  const uploads = useUploads(memory)
  const input = useRef<HTMLInputElement>(null)
  const [over, setOver] = useState(false)
  const drop = (e: DragEvent) => {
    e.preventDefault()
    setOver(false)
    void uploads.send([...e.dataTransfer.files])
  }
  return (
    <div className="workspace-page documents-page">
      <h1 className="text-2xl font-semibold tracking-tight">Documents</h1>
      <p className="mt-1 text-sm text-muted">
        Votre base de connaissances : votre profil, et vos bulletins de salaire, offre de prêt,
        relevés, compromis… Le profil et les documents en mémoire sont lus par l’assistant dans
        toutes vos conversations, pour qu’il connaisse votre situation sans que vous la répétiez.
        Les images collées dans une conversation y restent. Tout ceci n’est visible que de vous.
      </p>
      {!!docs.data?.length && (
        <p className="mt-4 inline-flex items-center gap-2 rounded-lg border border-line bg-panel px-3 py-2 text-sm">
          <Brain size={15} aria-hidden="true" className="text-accent-fg" />
          <span>
            <span className="font-medium">Mémoire de l’assistant</span> · {memorySummary(docs.data)}
          </span>
        </p>
      )}
      <ProfileEditor />
      {locked ? (
        <div className="mt-6">
          <Paywall title="Faire lire vos documents à l’assistant">
            Compromis, diagnostics, offre de prêt, procès-verbaux de copropriété : l’assistant les
            lit et en tire les chiffres et les risques, dans toutes vos conversations. Réservé aux
            abonnés.
          </Paywall>
        </div>
      ) : (
        <div
          onDragOver={(e) => {
            e.preventDefault()
            setOver(true)
          }}
          onDragLeave={() => setOver(false)}
          onDrop={drop}
          className={`mt-6 flex flex-col items-center gap-2 rounded-xl border border-dashed p-6 text-center ${
            over ? 'border-accent bg-panel-hover' : 'border-line'
          }`}
        >
          <button
            type="button"
            disabled={uploads.busy}
            // Stryker disable next-line OptionalChaining: the ref is set while its button is on screen
            onClick={() => input.current?.click()}
            className="inline-flex items-center gap-1.5 rounded-md bg-accent-strong px-3 py-1.5 text-sm font-medium text-white hover:bg-accent-hover disabled:opacity-50"
          >
            <Upload size={15} aria-hidden="true" /> Envoyer un PDF
          </button>
          <p className="text-xs text-muted">ou déposez-le ici · 10 Mo au plus</p>
          <label className="mt-1 inline-flex items-center gap-2 text-xs">
            <input type="checkbox" checked={memory} onChange={(e) => setMemory(e.target.checked)} />
            Garder en mémoire pour toutes les conversations
          </label>
          <input
            ref={input}
            type="file"
            accept="application/pdf,.pdf"
            multiple
            hidden
            aria-label="Choisir un PDF"
            onChange={(e) => {
              // Stryker disable next-line ArrayDeclaration: a file input always has its list
              const files = e.target.files ?? []
              void uploads.send([...files])
              e.target.value = ''
            }}
          />
        </div>
      )}
      <p
        role={uploads.status?.error ? 'alert' : 'status'}
        className={`mt-3 text-sm empty:hidden ${uploads.status?.error ? 'text-accent-fg' : 'text-muted'}`}
      >
        {uploads.status?.text}
      </p>
      {docs.isPending && <DocumentsSkeleton />}
      {docs.isError && (
        <p role="alert" className="mt-6 text-sm">
          Les documents ne se chargent pas.
        </p>
      )}
      {docs.data?.length === 0 && !locked && (
        <p className="mt-6 text-sm text-muted">Vous n’avez encore envoyé aucun document.</p>
      )}
      {CATEGORIES.map((c) => (
        <Shelf
          key={c.key}
          shelf={c.key}
          label={c.label}
          hint={c.hint}
          docs={docs.data?.filter((d) => d.category === c.key) ?? []}
        />
      ))}
    </div>
  )
}

import { ArrowDown, SquarePen } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link, useLocation, useNavigate, useParams, useSearchParams } from 'react-router'
import { useAgent, useAgents } from '../../api/agents'
import {
  useChat,
  useCreateChat,
  useModels,
  useStopAnswer,
  type ListingsBlock,
  type UiBlock,
} from '../../api/chats'
import { isRefusal, type Agent, type DocumentRef, type SearchCriteria } from '../../api/client'
import { useDocuments } from '../../api/documents'
import { useQuestionsLeft } from '../../api/plan'
import { Skeleton } from '../../components/Skeleton'
import { wideScreen } from '../../lib/screen'
import { useShell } from '../../lib/shell'
import { AgentAvatar } from '../agents/AgentAvatar'
import { ListingChat } from '../listings/opener'
import { Composer } from './Composer'
import { toRef } from './images'
import { Messages, MessagesSkeleton } from './Messages'
import { NoQuestionLeft, QuestionsLeft } from './QuestionsLeft'
import { blockKey } from './links'
import { SplitPanel } from './SplitPanel'
import { useChatStream } from './useChatStream'
import { useStickToBottom } from './useStickToBottom'

interface Pending {
  send?: string
  documents?: DocumentRef[]
  // The pickers' choices of the page that created the conversation.
  model?: string | null
  council?: string
}

/** What the person picked on this page, per conversation (« new » before it has an id).
 * A pick wins over what the conversation stores, for as long as the page stays open. */
interface Picks {
  model?: string
  council?: string
}

/** `/chat?document=…` (« Analyser » on the Documents page) joins that document. */
function usePreset(id: string | undefined, preset: string | null): DocumentRef[] {
  const docs = useDocuments({ enabled: !id && !!preset })
  const doc = !id && preset ? docs.data?.find((d) => d.id === preset) : undefined
  return doc ? [toRef(doc)] : []
}

/** `/chat` (new conversation) and `/chat/:id`, with the split view of capture 1. */
export function ChatPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const location = useLocation()
  const chat = useChat(id)
  const modelQuery = useModels()
  const modelList = modelQuery.data
  const models = modelList?.models ?? []
  const [picks, setPicks] = useState<Record<string, Picks>>({})
  const pickKey = id ?? 'new'
  const pick = picks[pickKey] ?? {}
  const update = (patch: Picks) =>
    setPicks((all) => ({ ...all, [pickKey]: { ...all[pickKey], ...patch } }))
  // The conversation's own choices come first, when the configuration still offers them.
  const stored = chat.data?.chat
  const offered = (value: string | null | undefined) => models.some((m) => m.id === value)
  const ifOffered = (value: string | null | undefined) => (offered(value) ? value : null)
  const defaultModel = models.find((m) => m.default)?.id ?? null
  // '' is the default: the file's council_model, else the conversation's own model.
  const storedCouncil = offered(stored?.council_model) ? (stored?.council_model ?? '') : ''
  const councilChosen = pick.council ?? storedCouncil
  const [right, setRightState] = useState<ListingsBlock | null>(null)
  const { foldRail } = useShell()
  // Opening the split folds the rail on a wide screen: the explorer needs the room.
  const setRight = (block: ListingsBlock | null) => {
    if (block && !right && wideScreen()) foldRail()
    setRightState(block)
  }
  // The assistant's picks open on the right as they arrive, where there is room for both.
  const onBlock = (block: UiBlock) => {
    if (block.type === 'listings' && wideScreen()) setRight(block)
  }
  const { live, send, busy } = useChatStream(id, onBlock, chat.data?.pending)
  const create = useCreateChat()
  const stop = useStopAnswer(id)
  const { month, left } = useQuestionsLeft()
  // Another conversation starts without the previous one's panel.
  const [shownFor, setShownFor] = useState(id)
  if (shownFor !== id) {
    setShownFor(id)
    setRightState(null)
  }
  // `/chat?agent=…` starts a conversation with that agent, `/chat` with the general
  // agent (the server's default); an existing chat keeps the agent it was started with.
  const [params] = useSearchParams()
  const wanted = params.get('agent')
  const chosenAgent = useAgent(id ? chat.data?.chat.agent_id : wanted).data
  const byDefault = !id && !wanted
  const general = useAgents({ enabled: byDefault }).data?.find((a) => a.consults)
  const agent = byDefault ? general : chosenAgent
  // As the server picks it: this page's pick, the conversation's, the agent's
  // (its settings), then the file's default.
  const chosen = pick.model ?? ifOffered(stored?.model) ?? ifOffered(agent?.model) ?? defaultModel
  // Only a model picked here is sent: the server keeps it as the conversation's own.
  // Sending the agent's or the default would freeze it on the conversation, which
  // would then miss a later change of the agent's settings or of the file's default.
  const explicitModel = pick.model ?? null
  // Only the general agent consults specialists, so only its conversations choose their model.
  const consults = !!agent?.consults
  const councilName = models.find((m) => m.id === modelList?.council_default)?.label
  const specialists =
    consults && models.length > 1
      ? {
          value: councilChosen,
          defaultLabel: councilName ? `Par défaut : ${councilName}` : 'Comme l’agent général',
          onChange: (value: string) => update({ council: value }),
        }
      : undefined
  // null = untouched: the preset applies until the person changes the list.
  const [picked, setPicked] = useState<DocumentRef[] | null>(null)
  const preset = usePreset(id, params.get('document'))
  const attached = picked ?? preset

  // A first message typed on /chat: the chat is created, then sent from here.
  const state = location.state as Pending | null
  const pending = state?.send
  useEffect(() => {
    if (id && pending) {
      void navigate(location.pathname, { replace: true, state: null })
      // Stryker disable next-line OptionalChaining,ArrayDeclaration: `pending` is `state.send`, so `state` is set here, always by this page and always with its documents
      void send(pending, state?.model ?? null, state?.documents ?? [], 0, state?.council)
    }
  }, [id, pending]) // eslint-disable-line react-hooks/exhaustive-deps

  const onSend = (text: string) => {
    const documents = attached
    const council = consults ? councilChosen : undefined
    setPicked([])
    if (id)
      return void send(text, explicitModel, documents, chat.data?.messages.length ?? 0, council)
    create.mutate(wanted ?? undefined, {
      onSuccess: (c) =>
        void navigate(`/chat/${c.id}`, {
          state: { send: text, documents, model: explicitModel, council },
        }),
    })
  }

  // A network that failed says nothing about the conversation: one already read stays on
  // the page, and one never read is asked for again (`useChat`).
  if (id && isRefusal(chat.error)) {
    return (
      <div className="px-8 py-16 text-center">
        <h1 className="text-lg font-semibold">Conversation introuvable</h1>
        <Link to="/chat" className="mt-2 inline-block text-accent-fg hover:underline">
          Nouvelle conversation
        </Link>
      </div>
    )
  }
  if (id && !chat.data && !live && chat.errorUpdateCount > 0) {
    return (
      <div role="alert" className="px-8 py-16 text-center">
        <p className="font-medium">Le serveur ne répond pas.</p>
        <p className="mt-2 text-sm text-muted">
          La conversation s’affichera dès que la connexion reviendra.
        </p>
      </div>
    )
  }
  // An existing conversation still on its way: its title and messages are placeholders.
  const messages = chat.data?.messages ?? []
  const blank = messages.length === 0 && !live && !chat.data?.pending && !chat.data?.failure
  const loading = !!id && (chat.isPending || (blank && chat.isFetching))
  const empty = !loading && (!id || blank)
  // A search form's answer: its line and criteria, without the composer's documents.
  // Only drawn in a stored answer, so in a conversation already loaded.
  const onSearch = (text: string, criteria: SearchCriteria) => {
    const council = consults ? councilChosen : undefined
    void send(text, explicitModel, [], messages.length, council, criteria)
  }
  // One answer at a time: the composer waits, also for one written
  // while the page was closed — and offers to stop it.
  const answering = busy || create.isPending || !!chat.data?.pending
  const conversation = (
    <Conversation
      title={chat.data?.chat.title ?? 'Nouvelle conversation'}
      loading={loading}
      agent={agent}
      byDefault={byDefault}
      empty={empty}
      // Said only once the models are known: while they load, none is not yet a fact.
      noModel={!modelQuery.isPending && models.length === 0}
      // Each message sent, and each conversation opened, follows the answer from the end.
      followKey={`${id ?? ''}:${live?.started ?? ''}`}
    >
      {loading ? (
        <MessagesSkeleton />
      ) : (
        !empty && (
          <Messages
            chatId={id}
            messages={messages}
            live={live}
            pending={chat.data?.pending}
            // Stryker disable next-line OptionalChaining: the messages are drawn once the conversation is loaded
            failure={chat.data?.failure}
            onOpenRight={setRight}
            opened={right ? blockKey(right) : null}
            onSearch={onSearch}
            // Stryker disable next-line OptionalChaining: the messages are drawn once the conversation is loaded
            busy={busy || !!chat.data?.pending}
          />
        )
      )}
      {/* The last question keeps its composer, and « Arrêter », until it is answered. */}
      {month && left === 0 && !answering ? (
        <NoQuestionLeft month={month} />
      ) : (
        <>
          <QuestionsLeft />
          <Composer
            onSend={onSend}
            attached={attached}
            onAttached={setPicked}
            busy={(blank && chat.isRefetching) || answering}
            onStop={id && (busy || chat.data?.pending) ? () => stop.mutate() : undefined}
            // A new conversation's draft is per agent: « /chat?agent=… » keeps its own.
            draftKey={id ?? `new:${wanted ?? ''}`}
            models={models}
            model={chosen}
            onModel={(value) => update({ model: value })}
            specialists={specialists}
          />
        </>
      )}
    </Conversation>
  )
  return (
    <ListingChat.Provider value={id ?? null}>
      {right ? (
        <Split
          left={conversation}
          right={<SplitPanel key={blockKey(right)} block={right} onClose={() => setRight(null)} />}
        />
      ) : (
        conversation
      )}
    </ListingChat.Provider>
  )
}

// Stryker disable next-line StringLiteral: another word in place of '' adds a class no rule styles
const NO_CLASS = ''

function Conversation({
  title,
  loading,
  agent,
  byDefault,
  empty,
  noModel,
  followKey,
  children,
}: {
  title: string
  loading: boolean
  agent?: Agent
  /** Nobody was chosen: the page asks what is wanted rather than introducing the agent. */
  byDefault: boolean
  empty: boolean
  noModel: boolean
  followKey: string
  children: [React.ReactNode, React.ReactNode]
}) {
  const [list, composer] = children
  const { scroller, content, onScroll, atBottom, toBottom } = useStickToBottom(followKey)
  return (
    <div className={`flex h-full min-w-0 flex-col ${empty ? 'empty-chat' : NO_CLASS}`}>
      {/* pl-12: room for the rail's floating button on a phone. */}
      <header className="flex items-center shrink-0 justify-between border-b border-line py-3 pr-4 pl-12 md:py-5 md:pl-6">
        <div className="flex min-w-0 items-center gap-2">
          {agent && <AgentAvatar agent={agent} size="sm" />}
          {loading ? (
            <Skeleton className="h-3.5 w-40" />
          ) : (
            <h1 className="truncate font-semibold tracking-tight md:text-xl">{title}</h1>
          )}
          {agent && (
            <span className="max-w-[35%] shrink-0 truncate text-xs text-muted">
              avec {agent.name}
            </span>
          )}
        </div>
        <Link
          to="/chat"
          aria-label="Nouvelle conversation"
          className="rounded-md p-1.5 text-muted hover:bg-panel-hover hover:text-fg"
        >
          <SquarePen size={16} />
        </Link>
      </header>
      <div
        ref={scroller}
        onScroll={onScroll}
        className="relative min-h-0 flex-1 overflow-x-hidden overflow-y-auto"
      >
        <div ref={content} className="mx-auto w-full max-w-3xl px-4 py-6">
          {empty ? (
            <div className="pt-[10dvh] text-center">
              <img src="/favicon.svg" alt="" className="mx-auto mb-6 size-14" />
              <p className="text-3xl font-semibold tracking-tight md:text-4xl">
                {agent && !byDefault ? agent.name : 'Que cherchez-vous ?'}
              </p>
              <p className="mt-2 text-sm text-muted">
                {(!byDefault && agent?.description) ||
                  '« Appartement à Paris, j’ai 22 ans, 3 800 € brut, je travaille à Boulogne »'}
              </p>
              {noModel && (
                <p role="status" className="mt-4 text-sm text-muted">
                  Aucun modèle n’est configuré : l’administrateur doit renseigner providers.yaml.
                </p>
              )}
            </div>
          ) : (
            list
          )}
        </div>
        {!atBottom && (
          <button
            type="button"
            onClick={toBottom}
            aria-label="Aller en bas"
            className="sticky bottom-3 left-1/2 -translate-x-1/2 rounded-full border border-line bg-panel p-2 shadow"
          >
            <ArrowDown size={16} />
          </button>
        )}
      </div>
      <div className="mx-auto w-full max-w-3xl shrink-0 px-4 pt-3 pb-4">{composer}</div>
    </div>
  )
}

const SPLIT_KEY = 'arpent.split'
const SPLIT_MIN = 25
const SPLIT_MAX = 75

function clampShare(v: number): number {
  return Math.min(SPLIT_MAX, Math.max(SPLIT_MIN, v))
}

/** The share the person last chose for the conversation, 50 % by default. */
function savedShare(): number {
  try {
    const v = Number(localStorage.getItem(SPLIT_KEY))
    return v ? clampShare(v) : 50
  } catch {
    return 50
  }
}

/**
 * Two panes and a divider between them. Only the handle drags (pointer
 * captured, so a fast move or one over the map does not lose it, and a text
 * selection in the chat never resizes); the arrows, Home and End move it from
 * the keyboard, a double click puts it back in the middle. The share is kept
 * for the next split.
 */
function Split({ left, right }: { left: React.ReactNode; right: React.ReactNode }) {
  const [share, setShareState] = useState(savedShare)
  const [dragging, setDragging] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  const setShare = (next: number | ((s: number) => number)) =>
    setShareState((s) => {
      const v = clampShare(typeof next === 'function' ? next(s) : next)
      try {
        localStorage.setItem(SPLIT_KEY, String(Math.round(v)))
      } catch {
        // Private mode: the share simply is not kept.
      }
      return v
    })
  const follow = (e: React.PointerEvent) => {
    const rect = box.current?.getBoundingClientRect()
    if (!dragging || !rect || rect.width === 0) return
    setShare(((e.clientX - rect.left) / rect.width) * 100)
  }
  const onKey = (e: React.KeyboardEvent) => {
    const step = e.shiftKey ? 1 : 5
    if (e.key === 'ArrowLeft') setShare((s) => s - step)
    else if (e.key === 'ArrowRight') setShare((s) => s + step)
    else if (e.key === 'Home') setShare(SPLIT_MIN)
    else if (e.key === 'End') setShare(SPLIT_MAX)
    else return
    e.preventDefault()
  }
  // On a phone the panel covers the conversation; its « × » brings it back.
  return (
    <div ref={box} className={`flex h-full ${dragging ? 'cursor-col-resize select-none' : ''}`}>
      <div
        style={{ '--share': `${share}%` } as React.CSSProperties}
        className={`w-full min-w-0 md:w-(--share) ${dragging ? 'pointer-events-none' : ''}`}
      >
        {left}
      </div>
      <div
        role="separator"
        aria-orientation="vertical"
        aria-label="Redimensionner"
        aria-valuenow={Math.round(share)}
        aria-valuemin={SPLIT_MIN}
        aria-valuemax={SPLIT_MAX}
        aria-valuetext={`Conversation ${Math.round(share)} %`}
        title="Glisser pour redimensionner, double-clic pour revenir au milieu"
        tabIndex={0}
        onKeyDown={onKey}
        onPointerDown={(e) => {
          if (e.button !== 0) return
          e.preventDefault()
          e.currentTarget.setPointerCapture?.(e.pointerId)
          setDragging(true)
        }}
        onPointerMove={follow}
        onPointerUp={() => setDragging(false)}
        onPointerCancel={() => setDragging(false)}
        onDoubleClick={() => setShare(50)}
        // A 12 px target around a 1 px rule, with a grip in its middle.
        className="group relative z-10 -mx-1.5 hidden w-3 shrink-0 cursor-col-resize touch-none justify-center focus:outline-none md:flex"
      >
        <span
          aria-hidden
          className={`h-full w-px transition-colors group-hover:bg-accent group-focus-visible:bg-accent ${
            dragging ? 'bg-accent' : 'bg-line'
          }`}
        />
        <span
          aria-hidden
          className={`absolute top-1/2 h-8 w-1.5 -translate-y-1/2 rounded-full border transition-colors group-hover:border-accent group-hover:bg-accent ${
            dragging ? 'border-accent bg-accent' : 'border-line bg-panel'
          }`}
        />
      </div>
      <div
        className={`fixed inset-0 z-40 min-w-0 md:static md:z-auto md:flex-1 ${
          dragging ? 'pointer-events-none' : ''
        }`}
      >
        {right}
      </div>
    </div>
  )
}

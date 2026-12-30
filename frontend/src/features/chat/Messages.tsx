import { FileText } from 'lucide-react'
import { memo } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import type { ListingsBlock, UiBlock } from '../../api/chats'
import type { ChatMessage, DocumentRef, PendingAnswer, SearchCriteria } from '../../api/client'
import { fileUrl } from '../../api/documents'
import { Skeleton, SkeletonGroup, SkeletonText } from '../../components/Skeleton'
import { elapsed } from '../../lib/elapsed'
import { formatFullDate, formatMessageTime } from '../../lib/format'
import { answerTimes } from './answerTimes'
import { ActionBlockView } from './ActionBlockView'
import { CashflowBlockView } from './CashflowBlockView'
import { ChartBlockView } from './ChartBlockView'
import { ChatImage } from './ChatImage'
import { ComparisonBlockView } from './ComparisonBlockView'
import { ConsultedAgents, type ConsultedAgent } from './ConsultedAgents'
import { joinAnswers } from './joinAnswers'
import { blockKey } from './links'
import { ListingsBlockView } from './ListingsBlockView'
import { SearchFormBlockView } from './SearchFormBlockView'
import { Thinking } from './Thinking'
import { ToolsDisclosure } from './ToolsDisclosure'
import type { LiveAnswer } from './useChatStream'

interface Props {
  /** The stored conversation, whose cash-flow cards can be changed. */
  chatId?: string
  messages: ChatMessage[]
  live: LiveAnswer | null
  /** An answer written while nobody followed its stream (the page was left). */
  pending?: PendingAnswer | null
  /** Why the last question got no whole answer (the site stopped, the model refused). */
  failure?: string | null
  onOpenRight: (block: ListingsBlock | null) => void
  /** `blockKey` of the card shown on the right, if any. */
  opened?: string | null
  /** Sends what a search form says as the person's next message. */
  onSearch?: (text: string, criteria: SearchCriteria) => void
  /** An answer is on its way: a search form waits for it to end. */
  busy?: boolean
}

/** The conversation: stored messages, then the answer being streamed. */
export function Messages({
  chatId,
  messages,
  live,
  pending,
  failure,
  onOpenRight,
  opened = null,
  onSearch,
  busy = false,
}: Props) {
  // A read on return may already contain the answer, or only some steps.
  // Show the live turn once until the server confirms the answer is stored.
  const asked = !!live && messages.length > live.baseline
  const answered = !!live && !pending && messages.length > live.baseline + 1
  const history = live && pending ? messages.slice(0, live.baseline + 1) : messages
  // The last answer is still being written: no « répondu en » on it yet.
  const writing = (!!live && !answered) || (!live && !!pending)
  // Counted above on the stored messages, drawn below one bubble per answer.
  // Each card keeps its place in its stored message: one bubble joins several.
  const shown = joinAnswers(history.map(withPlaces))
  const timing = answerTimes(shown, writing)
  // How the person answered each answer's search form: the message after it
  // (its criteria, or null when typed), the question being sent, or not yet.
  const replyTo = (i: number): SearchCriteria | null | undefined => {
    const next = shown[i + 1]
    // Answers are joined (`joinAnswers`): the message after one is a question.
    if (next) return next.search_form ?? null
    return live && !asked ? (live.form ?? null) : undefined
  }
  const form = { onSearch, busy }
  // Keyed by their place, not their id: the stored answer takes over from the
  // live one without its cards starting again (the ad one was at, what a card
  // remembers to undo). One list per conversation: a place means nothing in another.
  const turns = shown.map((m, i) =>
    m.role === 'user' ? (
      <UserBubble key={i} text={m.content} documents={m.documents ?? []} at={m.created_at} />
    ) : (
      <Answer
        key={i}
        text={m.content}
        tools={m.tools}
        blocks={m.blocks as unknown as UiBlock[]}
        chatId={chatId}
        onOpenRight={onOpenRight}
        opened={opened}
        at={m.created_at}
        took={timing.get(m.id)}
        stopped={m.stopped}
        form={{ ...form, sent: replyTo(i) }}
      />
    ),
  )
  if (live && (!answered || live.error)) {
    if (!asked)
      turns.push(
        <UserBubble
          key={turns.length}
          text={live.question}
          documents={live.documents}
          at={live.started}
        />,
      )
    turns.push(
      <Answer
        key={turns.length}
        text={live.text}
        tools={live.tools}
        blocks={live.blocks}
        onOpenRight={onOpenRight}
        opened={opened}
        // Until the stream ends, not the refetch: a finished answer waits for its stored copy.
        pending={!live.error && !live.finished}
        lost={live.lost}
        since={live.started}
        error={live.error}
        form={form}
      />,
    )
  }
  return (
    <ol key={chatId} className="flex flex-col gap-6" aria-live="polite">
      {turns}
      {!live && pending && (
        <li className="flex flex-col gap-3" aria-busy="true">
          <Thinking
            since={pending.started_at ?? pending.created_at}
            queued={pending.status === 'queued'}
          />
        </li>
      )}
      {!live && !pending && failure && (
        <li>
          <Failure>{failure}</Failure>
        </li>
      )}
    </ol>
  )
}

function Failure({ children }: { children: string }) {
  return (
    <p role="alert" className="text-sm text-danger-fg">
      {children}
    </p>
  )
}

/** The message's cash-flow cards, each told where it is stored (`CashflowBlock.place`). */
function withPlaces(m: ChatMessage): ChatMessage {
  const blocks = m.blocks.map((b, index) =>
    // Stryker disable next-line ConditionalExpression: nothing but a cash-flow card reads its place
    b.type === 'cashflow' ? { ...b, place: { message: m.id, index } } : b,
  )
  return { ...m, blocks }
}

/** When a message was sent, and for an answer how long it took. */
function Stamp({ at, took, align }: { at: number; took?: number; align: 'start' | 'end' }) {
  return (
    <p className={`text-xs text-muted ${align === 'end' ? 'self-end' : ''}`}>
      <time dateTime={new Date(at * 1000).toISOString()} title={formatFullDate(at)}>
        {formatMessageTime(at)}
      </time>
      {took !== undefined &&
        // Stored to the second: 0 is « under one ».
        ` · répondu en ${took < 1 ? 'moins d’une seconde' : elapsed(took)}`}
    </p>
  )
}

/** A stored conversation on its way: a few bubbles, the questions to the right, the answers to the left. */
export function MessagesSkeleton() {
  return (
    <SkeletonGroup label="Chargement de la conversation…" className="flex flex-col gap-6">
      <SkeletonText lines={3} />
      <Skeleton className="h-9 w-2/5 self-end" />
      <SkeletonText lines={2} />
      <Skeleton className="h-9 w-1/3 self-end" />
    </SkeletonGroup>
  )
}

function UserBubble({
  text,
  documents,
  at,
}: {
  text: string
  documents: DocumentRef[]
  at: number
}) {
  return (
    <li className="flex max-w-[85%] flex-col items-end gap-1 self-end">
      {documents.length > 0 && (
        <ul aria-label="Documents joints" className="flex flex-wrap justify-end gap-1.5">
          {documents.map((d) =>
            d.image ? (
              <li key={d.id}>
                <a href={fileUrl(d.id)} title={`Télécharger ${d.name}`}>
                  <img
                    src={fileUrl(d.id)}
                    alt={d.name}
                    className="max-h-48 max-w-full rounded-lg border border-line object-contain"
                  />
                </a>
              </li>
            ) : (
              <li
                key={d.id}
                className="flex items-center gap-1 rounded-md border border-line px-2 py-0.5 text-xs text-muted"
              >
                <FileText size={12} aria-hidden="true" /> {d.name}
              </li>
            ),
          )}
        </ul>
      )}
      <p className="rounded-2xl bg-panel-hover px-4 py-2 text-sm whitespace-pre-wrap">{text}</p>
      <Stamp at={at} align="end" />
    </li>
  )
}

interface AnswerProps {
  text: string
  tools: { name: string; ok?: boolean; duration_ms?: number; consulted?: ConsultedAgent[] }[]
  blocks: UiBlock[]
  chatId?: string
  onOpenRight: (block: ListingsBlock | null) => void
  opened: string | null
  pending?: boolean
  /** The page lost the stream of it, and is getting back to it. */
  lost?: boolean
  since?: number
  error?: string | null
  /** When it was stored (epoch seconds); a live answer has none yet. */
  at?: number
  /** Seconds from the question to this, the answer's last message. */
  took?: number
  /** Cut short: stopped by the person, or past its time. */
  stopped?: boolean
  /** What a search form in it needs (`SearchFormBlockView`). */
  form: {
    onSearch?: (text: string, criteria: SearchCriteria) => void
    busy: boolean
    sent?: SearchCriteria | null
  }
}

// Avoid reparsing the entire history for every token.
const Markdown = memo(ReactMarkdown)
const MARKDOWN_OPTIONS = { components: { img: ChatImage }, remarkPlugins: [remarkGfm] }

function Answer({
  text,
  tools,
  blocks,
  chatId,
  onOpenRight,
  opened,
  pending,
  lost,
  since,
  error,
  at,
  took,
  stopped,
  form,
}: AnswerProps) {
  return (
    <li className="flex flex-col gap-3" aria-busy={pending || undefined}>
      <ToolsDisclosure tools={tools} />
      <ConsultedAgents tools={tools} pending={pending} />
      {text && (
        // react-markdown renders no raw HTML: a model echoing an ad's text
        // cannot inject markup (THREAT_MODEL T8). Its images go through the
        // photo proxy, never to a host the model chose (T26).
        <div className="prose-chat text-sm leading-relaxed">
          <Markdown {...MARKDOWN_OPTIONS}>{text}</Markdown>
        </div>
      )}
      {blocks.map((b, i) =>
        b.type === 'listings' ? (
          <ListingsBlockView
            key={i}
            block={b}
            opened={opened === blockKey(b)}
            onOpenRight={onOpenRight}
          />
        ) : b.type === 'chart' ? (
          <ChartBlockView key={i} block={b} />
        ) : b.type === 'cashflow' ? (
          <CashflowBlockView key={i} block={b} chatId={chatId} />
        ) : b.type === 'search_form' ? (
          <SearchFormBlockView
            key={i}
            block={b}
            sent={form.sent}
            // Until it is stored, the answer that shows it is still being written.
            busy={form.busy || !!pending}
            onSubmit={form.onSearch}
          />
        ) : b.type === 'action' ? (
          <ActionBlockView key={i} block={b} />
        ) : b.type === 'comparison' ? (
          <ComparisonBlockView key={i} block={b} />
        ) : null,
      )}
      {/* Under what is already written: the turn may go on with more tools
          after a first paragraph, and the person must see it is not over. */}
      {pending && <Thinking since={since} lost={lost} />}
      {stopped && <p className="text-sm text-muted italic">Réponse interrompue.</p>}
      {error && <Failure>{error}</Failure>}
      {at !== undefined && <Stamp at={at} took={took} align="start" />}
    </li>
  )
}

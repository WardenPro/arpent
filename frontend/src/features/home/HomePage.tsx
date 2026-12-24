import { ArrowUp, Bell, Calculator, FileText, Search, Sparkles } from 'lucide-react'
import { useRef, useState } from 'react'
import { Link } from 'react-router'
import { useAgents } from '../../api/agents'
import type { Me } from '../../api/client'
import { useNotifications } from '../../api/notifications'
import { useQuestionsLeft } from '../../api/plan'
import { Select } from '../../components/Select'
import { NoQuestionLeft, QuestionsLeft } from '../chat/QuestionsLeft'
import { useAskInNewChat } from '../chat/useAskInNewChat'
import { Conversations } from './Conversations'
import { Favorites } from './Favorites'
import { News } from './News'
import { Searches } from './Searches'
import { BLOCK } from './Section'

/** The picker's value for the assistant alone: every tool, no specialist. */
const ALONE = 'seul'

/** The question box: creates a conversation and sends from the chat page. */
function Ask() {
  const [text, setText] = useState('')
  const input = useRef<HTMLTextAreaElement>(null)
  const [agentId, setAgentId] = useState('')
  const agents = useAgents().data ?? []
  const { ask, isPending, isError } = useAskInNewChat()
  const { month, left } = useQuestionsLeft()
  const send = () => {
    const question = text.trim()
    if (question) ask(question, agentId === ALONE ? null : agentId || undefined)
  }
  return (
    <section
      // Stryker disable next-line StringLiteral: the look only, no behaviour hangs on it
      className={`${BLOCK} bg-[radial-gradient(ellipse_at_top_right,rgba(240,97,45,.21),transparent_65%)]`}
    >
      <p className="text-xs font-semibold tracking-[.14em] text-accent-fg uppercase">
        Assistant Arpent
      </p>
      <h2 className="mt-1.5 mb-3 text-xl font-semibold tracking-tight @lg:text-2xl">
        Que cherchez-vous aujourd’hui ?
      </h2>
      {month && left === 0 ? (
        <NoQuestionLeft month={month} />
      ) : (
        <form
          className="flex min-h-0 flex-1 flex-col rounded-2xl border border-fg/20 bg-panel p-3 shadow-sm focus-within:border-accent"
          onSubmit={(e) => {
            e.preventDefault()
            send()
          }}
        >
          <textarea
            ref={input}
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault()
                send()
              }
            }}
            rows={2}
            aria-label="Votre question"
            placeholder="Posez une question sur votre projet immobilier…"
            className="block min-h-6 w-full flex-1 resize-none bg-transparent outline-none placeholder:text-muted"
          />
          <div className="mt-2 flex items-center justify-between gap-2">
            <label className="flex min-w-0 items-center gap-2 rounded-full border border-line bg-panel-hover px-3 py-2 text-xs">
              <Sparkles size={16} className="shrink-0 text-accent-fg" />
              <Select
                className="max-w-60 min-w-0 rounded"
                aria-label="Choisir un agent"
                value={agentId}
                onChange={(e) => setAgentId(e.target.value)}
              >
                {/* The server's default: the general agent, which asks the others. */}
                <option value="">
                  {agents.find((a) => a.consults)?.name ?? 'Agent par défaut'}
                </option>
                {agents
                  .filter((a) => !a.consults)
                  .map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.name}
                    </option>
                  ))}
                <option value={ALONE}>Assistant seul, sans spécialistes</option>
              </Select>
            </label>
            <button
              type="submit"
              disabled={!text.trim() || isPending}
              aria-label="Demander à l’assistant"
              className="rounded-xl bg-accent p-2.5 text-black disabled:cursor-not-allowed disabled:opacity-70"
            >
              <ArrowUp size={20} />
            </button>
          </div>
          {isError && (
            <p role="alert" className="mt-2 text-sm">
              Envoi impossible. Réessayez.
            </p>
          )}
        </form>
      )}
      <QuestionsLeft />
      <div className="mt-3 flex flex-wrap gap-2 text-xs [&>*]:flex [&>*]:items-center [&>*]:gap-2 [&>*]:rounded-full [&>*]:border [&>*]:border-line [&>*]:px-3 [&>*]:py-2 [&>*:hover]:bg-panel-hover">
        <Link to="/annonces">
          <Search size={15} />
          Trouver un bien
        </Link>
        {left !== 0 && (
          <button
            type="button"
            onClick={() => {
              if (!text.trim())
                setText('Quel est mon budget pour acheter avec un revenu mensuel net de ')
              // Stryker disable next-line OptionalChaining: the ref is set while its button is on screen
              input.current?.focus()
            }}
          >
            <Calculator size={15} />
            Estimer mon budget
          </button>
        )}
        <Link to="/documents">
          <FileText size={15} />
          Mes documents
        </Link>
      </div>
    </section>
  )
}

/**
 * « Accueil » : ask, pick up a conversation, see the ads of a search and the
 * favourites. On a wide screen the four blocks share the window's height, so
 * the page does not scroll; under 45rem high, or on a narrow one, it does.
 */
export function HomePage({ me }: { me: Me }) {
  const first = me.name.trim().split(' ')[0] || me.email
  const unread = useNotifications().data?.unread ?? 0
  return (
    <div className="@container h-full">
      {/* Only the header extends past the cards on the right. The greeting keeps their left edge. */}
      <div className="grid grid-cols-[1fr_min(100%,2200px)_1fr] gap-y-4 pt-3 pb-6 @5xl:h-full @5xl:min-h-[45rem] @5xl:grid-rows-[auto_1fr]">
        <div className="col-[2/-1] grid min-w-0 grid-cols-[1fr_auto] items-center gap-3 px-4 @5xl:flex @5xl:gap-4 @5xl:px-6">
          <h1
            title={first}
            className="min-w-0 flex-1 pl-10 text-xl font-semibold tracking-tight wrap-anywhere @sm:text-2xl @2xl:text-3xl max-md:line-clamp-2 md:truncate md:pl-0"
          >
            Bonjour {first}
            <span aria-hidden="true" className="text-accent">
              .
            </span>
          </h1>
          <News />
          <div className="col-start-2 row-start-1 flex shrink-0 items-center gap-2 self-start @md:gap-4 @5xl:self-center">
            <Link
              to="/annonces"
              aria-label="Rechercher un bien"
              className="p-1 text-muted hover:text-fg"
            >
              <Search size={19} />
            </Link>
            <Link
              to="/notifications"
              aria-label={`Mes alertes (${unread} non lues)`}
              className="relative p-1 text-muted hover:text-fg"
            >
              <Bell size={19} />
              {unread > 0 && (
                <span className="absolute top-0 right-0 size-2 rounded-full bg-accent" />
              )}
            </Link>
            <Link
              to="/compte"
              aria-label="Voir mon compte"
              className="grid size-9 place-items-center rounded-full bg-accent-strong font-semibold text-white"
            >
              {first.slice(0, 1).toUpperCase()}
            </Link>
          </div>
        </div>
        <div className="home-panels col-start-2 grid min-w-0 grid-cols-1 gap-4 px-4 @5xl:min-h-0 @5xl:grid-cols-[minmax(0,1.45fr)_minmax(0,1fr)] @5xl:px-6">
          <Ask />
          <Conversations />
          <Searches />
          <Favorites />
        </div>
      </div>
    </div>
  )
}

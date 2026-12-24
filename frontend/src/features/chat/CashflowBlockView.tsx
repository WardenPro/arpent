import { useId, useRef, useState, type ReactNode, type RefObject } from 'react'
import { Link } from 'react-router'
import {
  saveCashflowFigures,
  useStoreCard,
  type CardPlace,
  type CashflowBlock,
  type CashflowFigures,
  type CashflowItem,
} from '../../api/chats'
import { useLocked } from '../../api/plan'
import { LockedAction } from '../../components/Paywall'
import { useListingOrigin } from '../listings/opener'
import { CashflowDetails } from './CashflowDetails'
import { CashflowEditor } from './CashflowEditor'
import { signed, tone } from './money'

/** Within this many euros a month, a property neither earns nor costs. */
const EVEN = 50

/** The result in words, for who does not read figures. */
function verdict(after: number): string {
  if (after > EVEN) return 'Le bien vous rapporte de l’argent.'
  if (after >= 0) return 'Le bien se paie tout seul, sans plus.'
  if (after >= -EVEN) return 'Le bien se paie presque tout seul.'
  return 'Le bien vous coûte de l’argent.'
}

/** What to settle first, in a few words; the full lines are in the details. */
function toCheck(item: CashflowItem): string[] {
  // A card stored before the short words were: its lines are still one click away.
  return item.to_check ?? (item.checks?.length ? ['voir les détails'] : [])
}

/** Where a property's figures are changed, when the card is stored and kept them. */
interface Edit {
  chatId: string
  place: CardPlace
  /** Which of the card's properties. */
  n: number
  /** The changes sent from the card so far, whichever property they were for. */
  sentRef: RefObject<number>
}

interface RentalProps {
  item: CashflowItem
  block: CashflowBlock
  edit?: Edit
}

/** Under the amount: what it means, what to check, and two ways further in. */
function Summary({ item, block, edit, link }: RentalProps & { link?: ReactNode }) {
  const [panel, setPanel] = useState<'details' | 'form' | null>(null)
  const id = useId()
  const todo = toCheck(item)
  const toggle = (which: 'details' | 'form') => setPanel((p) => (p === which ? null : which))
  return (
    <>
      <p className="mt-1 text-sm">{verdict(item.monthly.cashflow_after_tax)}</p>
      {todo.length > 0 && (
        <p className="mt-3 text-sm">
          <span className="font-medium text-accent-fg">À vérifier :</span> {todo.join(', ')}.
        </p>
      )}
      {item.changes && item.changes.length > 0 && (
        <p className="mt-3 text-sm text-muted">Calculé avec vos chiffres.</p>
      )}
      <div className="mt-4 flex flex-wrap items-center gap-2">
        <button
          type="button"
          aria-expanded={panel === 'details'}
          aria-controls={`${id}-details`}
          onClick={() => toggle('details')}
          className={BUTTON}
        >
          {panel === 'details' ? 'Masquer les détails' : 'Détails'}{' '}
          <span className="sr-only">de {item.label}</span>
        </button>
        {edit && (
          <EditFigures
            label={item.label}
            open={panel === 'form'}
            controls={`${id}-form`}
            onToggle={() => toggle('form')}
          />
        )}
        {link}
      </div>
      {panel === 'details' && <CashflowDetails id={`${id}-details`} item={item} block={block} />}
      {edit && panel === 'form' && (
        <Figures id={`${id}-form`} item={item} terms={block.terms ?? {}} edit={edit} />
      )}
    </>
  )
}

/** The form, and the card the server computes again from it. */
function Figures({
  edit,
  ...form
}: {
  id: string
  item: CashflowItem
  terms: Partial<CashflowFigures>
  edit: Edit
}) {
  const { chatId, place, n, sentRef } = edit
  const store = useStoreCard(chatId)
  /** `null`: back to the assistant's figures. */
  const save = async (figures: CashflowFigures | null) => {
    // The last change sent wins: an earlier answer arriving late is dropped.
    // Stryker disable next-line UpdateOperator: only equality with the last one sent counts
    const mine = ++sentRef.current
    try {
      const card = await saveCashflowFigures(chatId, place, n, figures)
      if (mine === sentRef.current) store(place, card)
    } catch (e) {
      if (mine === sentRef.current) throw e
    }
  }
  return <CashflowEditor {...form} onSave={save} onReset={() => save(null)} />
}

/** « Modifier », or its padlock: the sums redone with one's own figures are a subscriber's. */
function EditFigures(props: {
  label: string
  open: boolean
  controls: string
  onToggle: () => void
}) {
  if (useLocked())
    return (
      // Stryker disable next-line StringLiteral: the look only, no behaviour hangs on it
      <LockedAction className={`${BUTTON} inline-flex items-center gap-1.5`}>
        Modifier les chiffres
      </LockedAction>
    )
  return (
    <button
      type="button"
      aria-expanded={props.open}
      aria-controls={props.controls}
      onClick={props.onToggle}
      className={BUTTON}
    >
      {props.open ? 'Fermer' : 'Modifier'}{' '}
      <span className="sr-only">les chiffres de {props.label}</span>
    </button>
  )
}

const BUTTON =
  // Stryker disable next-line StringLiteral: the buttons' look only, no behaviour hangs on it
  'rounded-lg border border-line px-3 py-1.5 text-sm hover:bg-panel-hover pointer-coarse:min-h-11'

/** The ad of a property, back to this conversation from there. */
function AdLink({ id, className, children }: { id: string; className: string; children: string }) {
  const origin = useListingOrigin()
  return (
    <Link to={`/annonces/${encodeURIComponent(id)}`} state={origin} className={className}>
      {children}
    </Link>
  )
}

/** One property: what is left each month, and nothing else to read. */
function Alone(props: RentalProps) {
  const { item } = props
  const after = item.monthly.cashflow_after_tax
  return (
    <article aria-label={item.label}>
      <h2 className="text-sm text-muted">
        {item.listing_id ? (
          <AdLink id={item.listing_id} className="hover:text-fg hover:underline">
            {item.label}
          </AdLink>
        ) : (
          item.label
        )}
      </h2>
      <p className={`mt-1 text-4xl font-bold tabular-nums ${tone(after)}`}>
        {signed(after)} <span className="text-base font-normal text-muted">par mois</span>
      </p>
      <Summary {...props} />
    </article>
  )
}

/** One of several: a line, its name and its amount; the rest once opened. */
function Line(props: RentalProps) {
  const { item } = props
  const [open, setOpen] = useState(false)
  const id = useId()
  const after = item.monthly.cashflow_after_tax
  return (
    <article aria-label={item.label} className="py-1">
      <h3>
        <button
          type="button"
          aria-expanded={open}
          aria-controls={id}
          onClick={() => setOpen((o) => !o)}
          className="group flex w-full items-center justify-between gap-3 py-2 text-left hover:text-accent-fg"
        >
          <span className="min-w-0 text-sm break-words">{item.label}</span>
          <span className="flex shrink-0 items-baseline gap-2">
            <span className={`text-lg font-bold tabular-nums ${tone(after)}`}>{signed(after)}</span>
            <span
              aria-hidden="true"
              className="text-muted transition-transform group-aria-expanded:rotate-90 motion-reduce:transition-none"
            >
              ›
            </span>
          </span>
        </button>
      </h3>
      {open && (
        <div id={id} className="pb-3">
          <Summary
            {...props}
            link={
              item.listing_id && (
                <AdLink id={item.listing_id} className="px-1 text-sm text-muted hover:underline">
                  Voir l’annonce
                </AdLink>
              )
            }
          />
        </div>
      )}
    </article>
  )
}

/**
 * The cash-flow the site computed for one or more rentals
 * (`ui_tools.present_cashflow`), made to be read at a glance: what is left
 * each month after tax, what it means, what to check. Everything else waits
 * behind « Détails ». Several properties are one line each, the best first.
 */
export function CashflowBlockView({ block, chatId }: { block: CashflowBlock; chatId?: string }) {
  const { items } = block
  // Ranked once: a property does not jump away while its figures are changed.
  const [ranks] = useState(() =>
    items
      .map((_, n) => n)
      .sort((a, b) => items[b]!.monthly.cashflow_after_tax - items[a]!.monthly.cashflow_after_tax),
  )
  const sentRef = useRef(0)
  const place = block.place
  // A card being streamed, or stored before its figures were kept, is shown only.
  // The same component either way: what is open stays open once the answer is stored.
  const editOf = (n: number): Edit | undefined =>
    chatId && place && items.every((i) => i.inputs) ? { chatId, place, n, sentRef } : undefined
  const propsOf = (n: number): RentalProps => ({ item: items[n]!, block, edit: editOf(n) })
  return (
    // A group, not a region: a conversation has several, and each would be the same landmark.
    <div
      role="group"
      aria-label={block.title}
      className="max-w-xl rounded-xl border border-line bg-panel p-4"
    >
      {items.length === 1 ? (
        <Alone {...propsOf(0)} />
      ) : (
        <>
          <h2 className="mb-1 text-sm text-muted">Ce qu’il vous reste chaque mois</h2>
          <ul className="divide-y divide-line">
            {ranks.map((n) => (
              <li key={n}>
                <Line {...propsOf(n)} />
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  )
}

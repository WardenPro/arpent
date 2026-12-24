import { useQuestionsLeft } from '../../api/plan'
import type { Month } from '../../api/client'
import { Paywall } from '../../components/Paywall'
import { formatCount } from '../../lib/format'

const DAY = new Intl.DateTimeFormat('fr-FR', { day: 'numeric', month: 'long', timeZone: 'UTC' })

/** « Il vous reste 2 questions offertes », above the message box of a free account. */
export function QuestionsLeft() {
  const { month, left } = useQuestionsLeft()
  if (!month?.once || !left) return null
  return (
    <p className="py-2 text-center text-xs text-muted">
      Il vous reste {formatCount(left, 'question offerte', 'questions offertes')}.
    </p>
  )
}

/** In place of the message box once no question is left: what opens it again. */
export function NoQuestionLeft({ month }: { month: Month }) {
  if (month.once)
    return (
      <Paywall title="Vos questions offertes sont utilisées">
        L’abonnement donne des questions chaque mois aux agents experts : budget, investissement,
        foncier, compromis. Vos conversations restent lisibles.
      </Paywall>
    )
  return (
    <p
      role="status"
      className="rounded-xl border border-line bg-panel p-4 text-center text-sm text-muted"
    >
      Vos {month.limit_questions} questions du mois sont utilisées. L’assistant repart le{' '}
      {DAY.format(new Date(month.resets_at * 1000))}.
    </p>
  )
}

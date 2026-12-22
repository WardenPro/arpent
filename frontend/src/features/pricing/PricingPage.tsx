import { Check } from 'lucide-react'
import { Link } from 'react-router'
import { useMonth } from '../../api/account'
import type { Month } from '../../api/client'
import { Skeleton, SkeletonGroup } from '../../components/Skeleton'

const DAY = new Intl.DateTimeFormat('fr-FR', { day: 'numeric', month: 'long' })
const USD = new Intl.NumberFormat('fr-FR', { style: 'currency', currency: 'USD' })
const COUNT = new Intl.NumberFormat('fr-FR')

// Links, not plain lines: on a phone the page scrolls, and a scrolling
// region needs something the keyboard can reach (axe).
const FREE: [string, string][] = [
  ['/annonces', 'Explorer les annonces déjà relevées, la carte des prix, les fiches'],
  ['/notifications', 'Favoris, recherches sauvegardées, alertes et notifications'],
  // MAX_DOCUMENTS and MAX_BYTES, arpent/documents/store.py. Their reading by the
  // assistant counts in the quota, like any answer.
  ['/documents', 'Vos documents (PDF) : jusqu’à 100, de 10\u00a0Mo au plus chacun'],
]

function limitText(spent: string, limit: number, show: (n: number) => string): string {
  return limit ? `${spent} sur ${show(limit)}` : `${spent} (pas de limite)`
}

/** « Votre mois » on its way: the heading, the figure, and three lines under it. */
function MonthSkeleton() {
  return (
    <SkeletonGroup
      label="Chargement de votre mois…"
      className="rounded-xl border border-line bg-panel p-5"
    >
      <Skeleton className="h-3.5 w-28" />
      <Skeleton className="mt-3 h-8 w-20" />
      <div className="mt-4 space-y-2.5">
        {[0, 1, 2].map((i) => (
          <Skeleton key={i} className="h-3.5 w-full" />
        ))}
      </div>
    </SkeletonGroup>
  )
}

function YourMonth({ month }: { month: Month }) {
  return (
    <section aria-labelledby="your-month" className="rounded-xl border border-line bg-panel p-5">
      <h2 id="your-month" className="text-sm font-semibold">
        Votre mois
      </h2>
      <p className="mt-2 text-3xl font-semibold">{Math.round(month.percent)} %</p>
      <dl className="mt-3 grid gap-1 text-sm">
        <div className="flex justify-between gap-4">
          <dt className="text-muted">Coût estimé</dt>
          <dd>{limitText(USD.format(month.spent_usd), month.limit_usd, (n) => USD.format(n))}</dd>
        </div>
        <div className="flex justify-between gap-4">
          <dt className="text-muted">Tokens</dt>
          <dd>
            {limitText(COUNT.format(month.tokens), month.limit_tokens, (n) => COUNT.format(n))}
          </dd>
        </div>
        <div className="flex justify-between gap-4">
          <dt className="text-muted">Remise à zéro</dt>
          <dd>le {DAY.format(new Date(month.resets_at * 1000))}</dd>
        </div>
      </dl>
    </section>
  )
}

/** « Tarifs » : nothing to pay; what the monthly quota is and what counts. */
export function PricingPage() {
  const monthQuery = useMonth()
  const month = monthQuery.data
  return (
    <div className="workspace-page pricing-page">
      <h1 className="text-2xl font-semibold tracking-tight">Tarifs</h1>
      <p className="mt-2 text-muted">
        Ce site est privé, sur invitation, et gratuit : il n’y a rien à payer ni d’abonnement.
      </p>
      <div className="mt-8 grid gap-4 md:grid-cols-2">
        <section aria-labelledby="free" className="rounded-xl border border-line bg-panel p-5">
          <h2 id="free" className="text-sm font-semibold">
            Hors quota
          </h2>
          <ul className="mt-3 space-y-2 text-sm">
            {FREE.map(([to, line]) => (
              <li key={to} className="flex gap-2">
                <Check size={15} aria-hidden="true" className="mt-0.5 shrink-0 text-success-fg" />
                <Link to={to} className="hover:underline">
                  {line}
                </Link>
              </li>
            ))}
          </ul>
        </section>
        {monthQuery.isPending ? <MonthSkeleton /> : month && <YourMonth month={month} />}
      </div>
      <section aria-labelledby="quota" className="mt-8 space-y-3 text-sm leading-relaxed">
        <h2 id="quota" className="text-base font-semibold">
          Le quota de l’assistant
        </h2>
        <p>
          Les réponses de l’assistant passent par un modèle d’IA qui coûte à chaque message. Chaque
          personne a donc un quota par mois, mesuré de deux façons : le coût estimé (d’après le prix
          des modèles) et le nombre de tokens lus et écrits. La jauge « Votre mois » de la barre
          latérale montre la plus remplie des deux.
        </p>
        <p>
          À 100 %, l’assistant ne prend plus de nouveau message jusqu’au 1er du mois suivant ; une
          réponse en cours n’est jamais coupée. L’administrateur peut relever votre quota.
        </p>
        <p>
          L’assistant travaille sur les annonces déjà relevées ; seul un compte administrateur peut
          lui faire lancer une recherche payante en direct.
        </p>
      </section>
    </div>
  )
}

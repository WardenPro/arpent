import { Check } from 'lucide-react'
import { useId } from 'react'
import { Link } from 'react-router'
import { useMonth } from '../../api/account'
import type { Month, Plan } from '../../api/client'
import { Skeleton, SkeletonGroup } from '../../components/Skeleton'

const DAY = new Intl.DateTimeFormat('fr-FR', { day: 'numeric', month: 'long' })
const USD = new Intl.NumberFormat('fr-FR', { style: 'currency', currency: 'USD' })
const COUNT = new Intl.NumberFormat('fr-FR')

// Links, not plain lines: on a phone the page scrolls, and a scrolling
// region needs something the keyboard can reach (axe).
type Lines = [to: string, line: string][]

const free = (plan: Plan): Lines => [
  ['/annonces', 'Les annonces relevées, la carte des prix, les fiches et leur écart au marché'],
  ['/carte', 'La preuve que votre ville est suivie : ventes notariées, loyers, annonces'],
  [
    '/notifications',
    'Favoris, recherches sauvegardées, alertes de nouveautés et de baisses de prix',
  ],
  ['/chat', `${plan.free_questions} questions aux agents experts, offertes une seule fois`],
  ['/annonces', 'Le prix d’offre conseillé d’un bien, celui de votre choix'],
]

const subscribed = (plan: Plan): Lines => [
  [
    '/agents',
    `${plan.month_questions ? `${plan.month_questions} questions par mois` : 'Questions sans limite'} aux agents experts : budget, investissement, foncier, compromis`,
  ],
  ['/chat', 'Le cash-flow d’un bien refait avec vos chiffres : apport, taux, loyer, charges'],
  ['/annonces', 'Le prix d’offre conseillé de tous les biens'],
  // MAX_DOCUMENTS and MAX_BYTES, arpent/documents/store.py.
  ['/documents', 'Vos documents lus par l’assistant : jusqu’à 100, de 10\u00a0Mo au plus chacun'],
  ['/agents', 'Les planifications : une question reposée à date fixe'],
  ['/notifications', 'La veille IA : votre recherche relancée, et les 3 biens à regarder'],
]

function Offer({
  name,
  price,
  intro,
  lines,
  yours,
}: {
  name: string
  price: string
  intro: string
  lines: Lines
  yours: boolean
}) {
  const id = useId()
  return (
    <section
      aria-labelledby={id}
      // Stryker disable next-line StringLiteral: the look only, « Votre compte » says it in words
      className={`rounded-xl border bg-panel p-5 ${yours ? 'border-accent' : 'border-line'}`}
    >
      <div className="flex items-center justify-between gap-3">
        <h2 id={id} className="text-sm font-semibold">
          {name}
        </h2>
        {yours && (
          <span className="rounded-full bg-panel-hover px-2.5 py-0.5 text-xs">Votre compte</span>
        )}
      </div>
      <p className="mt-2 text-3xl font-semibold">{price}</p>
      <p className="mt-1 text-sm text-muted">{intro}</p>
      <ul className="mt-4 space-y-2 text-sm">
        {lines.map(([to, line]) => (
          <li key={line} className="flex gap-2">
            <Check size={15} aria-hidden="true" className="mt-0.5 shrink-0 text-success-fg" />
            <Link to={to} className="hover:underline">
              {line}
            </Link>
          </li>
        ))}
      </ul>
    </section>
  )
}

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
  const { questions, limit_questions: given } = month
  if (month.once)
    return (
      <section aria-labelledby="your-month" className="rounded-xl border border-line bg-panel p-5">
        <h2 id="your-month" className="text-sm font-semibold">
          Vos questions offertes
        </h2>
        <p className="mt-2 text-3xl font-semibold">{limitText(`${questions}`, given, String)}</p>
        <p className="mt-1 text-sm text-muted">Elles sont offertes une seule fois.</p>
      </section>
    )
  return (
    <section aria-labelledby="your-month" className="rounded-xl border border-line bg-panel p-5">
      <h2 id="your-month" className="text-sm font-semibold">
        Votre mois
      </h2>
      <p className="mt-2 text-3xl font-semibold">{Math.round(month.percent)} %</p>
      <dl className="mt-3 grid gap-1 text-sm">
        <div className="flex justify-between gap-4">
          <dt className="text-muted">Questions</dt>
          <dd>{limitText(`${questions}`, given, String)}</dd>
        </div>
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

/** « Tarifs » : what is free, what the subscription adds, and how the questions count. */
export function PricingPage({ plan }: { plan: Plan }) {
  const monthQuery = useMonth()
  const month = monthQuery.data
  return (
    <div className="workspace-page pricing-page">
      <h1 className="text-2xl font-semibold tracking-tight">Tarifs</h1>
      <p className="mt-2 text-muted">
        Les données sont gratuites. L’abonnement paie l’IA qui travaille pour vous.
      </p>
      <div className="mt-8 grid gap-4 md:grid-cols-2">
        <Offer
          name="Gratuit"
          price="0 €"
          intro="Pour chercher et comparer."
          lines={free(plan)}
          yours={!plan.subscriber}
        />
        <Offer
          name="Abonné"
          price={`${plan.price_eur} € par mois`}
          intro="Tout le gratuit, et pour décider :"
          lines={subscribed(plan)}
          yours={plan.subscriber}
        />
      </div>
      {!plan.subscriber && (
        <section aria-labelledby="subscribe" className="mt-8 space-y-3 text-sm leading-relaxed">
          <h2 id="subscribe" className="text-base font-semibold">
            Comment s’abonner
          </h2>
          <p>
            Demandez-le à la personne qui vous a invité : un administrateur ouvre l’abonnement sur
            votre compte. Il n’y a pas encore de paiement en ligne.
          </p>
        </section>
      )}
      <section aria-labelledby="quota" className="mt-8 space-y-3 text-sm leading-relaxed">
        <h2 id="quota" className="text-base font-semibold">
          Les questions à l’assistant
        </h2>
        <div className="max-w-md">
          {monthQuery.isPending ? <MonthSkeleton /> : month && <YourMonth month={month} />}
        </div>
        <p>
          Un message envoyé, une question en arrière-plan ou une planification qui s’exécute
          comptent chacun pour une question. Une réponse en erreur ne compte pas.
        </p>
        <p>
          Quand elles sont utilisées, l’assistant ne prend plus de nouveau message ; une réponse en
          cours n’est jamais coupée. Celles d’un abonné reviennent le 1er du mois, et un
          administrateur peut en donner plus.
        </p>
        <p>
          Chaque réponse passe par un modèle d’IA qui coûte. Le coût estimé et le nombre de tokens
          ont donc aussi un plafond par mois, que seuls les modèles les plus chers font atteindre
          avant la dernière question.
        </p>
        <p>
          L’assistant travaille sur les annonces déjà relevées ; seul un compte administrateur peut
          lui faire lancer une recherche payante en direct.
        </p>
      </section>
    </div>
  )
}

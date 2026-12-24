import { Lock } from 'lucide-react'
import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { usePlan } from '../api/plan'

/**
 * In place of what only a subscriber has: a padlock, what the feature brings,
 * and where it is opened. Never a blurred or made-up figure behind it.
 */
export function Paywall({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section
      aria-label={title}
      className="flex items-start gap-3 rounded-xl border border-line bg-panel p-4 text-sm"
    >
      <span className="shrink-0 rounded-full bg-panel-hover p-2 text-accent-fg">
        <Lock size={16} aria-hidden="true" />
      </span>
      <div className="min-w-0">
        <p className="font-medium">{title}</p>
        <div className="mt-0.5 text-muted">{children}</div>
        <SeePlan className="mt-2" />
      </div>
    </section>
  )
}

/** « Voir l’abonnement » and its price: to « Tarifs », which says what it opens and how to get it. */
export function SeePlan({ className }: { className: string }) {
  const plan = usePlan()
  return (
    <Link
      to="/tarifs"
      // Stryker disable next-line StringLiteral: the look only, no behaviour hangs on it
      className={`${className} inline-block font-medium text-accent-fg hover:underline`}
    >
      Voir l’abonnement{plan && `, ${plan.price_eur} € par mois`}
    </Link>
  )
}

/** A button only a subscriber has, seen by a free account: same place, a padlock, to « Tarifs ». */
export function LockedAction({ children, className }: { children: string; className: string }) {
  return (
    <Link to="/tarifs" title="Réservé aux abonnés" className={className}>
      <Lock size={14} aria-hidden="true" className="text-muted" /> {children}
      <span className="sr-only">, réservé aux abonnés</span>
    </Link>
  )
}

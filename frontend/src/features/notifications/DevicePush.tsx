import { BellOff, BellRing } from 'lucide-react'
import { useDevicePush, type DevicePush as State } from '../../api/push'

const HINT: Record<State, string> = {
  loading: '',
  unsupported:
    'Ce navigateur ne reçoit pas de notifications. Sur iPhone, ajoutez d’abord le site à l’écran d’accueil.',
  unconfigured: 'Les notifications push ne sont pas encore configurées sur ce serveur.',
  denied:
    'Les notifications sont bloquées pour ce site : autorisez-les dans les réglages du navigateur.',
  off: 'Recevez les sélections de la veille IA et vos alertes même quand le site est fermé.',
  on: 'Cet appareil reçoit vos alertes et les sélections de la veille IA.',
}

/** « Notifications sur cet appareil » : Web Push on or off for this browser. */
export function DevicePush() {
  const { state, busy, error, enable, disable } = useDevicePush()
  return (
    <section
      aria-labelledby="device-push"
      className="mt-6 flex flex-wrap items-center gap-3 rounded-xl border border-line bg-panel px-4 py-3"
    >
      {state === 'on' ? (
        <BellRing size={16} aria-hidden="true" className="text-accent-fg" />
      ) : (
        <BellOff size={16} aria-hidden="true" className="text-muted" />
      )}
      <div className="min-w-0 flex-1">
        <h2 id="device-push" className="text-sm font-medium">
          Notifications sur cet appareil
        </h2>
        <p className="text-xs text-muted">{state === 'loading' ? 'Vérification…' : HINT[state]}</p>
        {error && (
          <p role="alert" className="text-xs text-accent-fg">
            {error}
          </p>
        )}
      </div>
      {(state === 'off' || state === 'on') && (
        <button
          type="button"
          disabled={busy}
          onClick={() => void (state === 'on' ? disable() : enable())}
          className="rounded-md border border-line px-3 py-1.5 text-sm hover:bg-panel-hover disabled:opacity-50"
        >
          {state === 'on' ? 'Désactiver' : 'Activer'}
        </button>
      )}
    </section>
  )
}

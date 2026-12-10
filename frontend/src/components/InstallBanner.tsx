import { Smartphone, X } from 'lucide-react'
import { useInstallOffer } from '../lib/install'

/**
 * Asks a phone user whether to install the site as an app: Chrome then puts
 * it on the home screen, where it opens full screen like any other app.
 */
export function InstallBanner() {
  const { offer, install, dismiss } = useInstallOffer()
  if (!offer) return null
  return (
    <section
      aria-labelledby="install-title"
      className="fixed inset-x-3 bottom-[calc(0.75rem+env(safe-area-inset-bottom))] z-20 mx-auto flex max-w-md items-start gap-3 rounded-xl border border-line bg-panel p-3 shadow-xl"
    >
      <img src="/icon-192.png" alt="" className="size-10 shrink-0 rounded-lg" />
      <div className="min-w-0 flex-1">
        <h2 id="install-title" className="text-sm font-medium">
          Installer l’application sur votre téléphone&nbsp;?
        </h2>
        {offer === 'prompt' ? (
          <p className="text-xs text-muted">
            Arpent s’ouvrira depuis l’écran d’accueil, en plein écran, comme une application.
          </p>
        ) : (
          <p className="text-xs text-muted">
            Touchez <span className="font-medium text-fg">Partager</span>, puis{' '}
            <span className="font-medium text-fg">« Sur l’écran d’accueil »</span>.
          </p>
        )}
        {offer === 'prompt' && (
          <div className="mt-2 flex gap-2">
            <button
              type="button"
              onClick={() => void install()}
              className="flex items-center gap-1.5 rounded-md bg-accent-strong px-3 py-1.5 text-sm font-medium text-white hover:bg-accent-hover"
            >
              <Smartphone size={14} aria-hidden="true" />
              Installer
            </button>
            <button
              type="button"
              onClick={dismiss}
              className="rounded-md border border-line px-3 py-1.5 text-sm hover:bg-panel-hover"
            >
              Plus tard
            </button>
          </div>
        )}
      </div>
      <button
        type="button"
        onClick={dismiss}
        aria-label="Fermer"
        className="rounded p-1 text-muted hover:text-fg"
      >
        <X size={16} />
      </button>
    </section>
  )
}

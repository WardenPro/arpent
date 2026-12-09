import { useResetLink } from '../../api/admin'
import type { AdminUser } from '../../api/client'
import { LinkField } from '../../components/AccountMenu'
import { Modal } from '../../components/Modal'

const PRIMARY =
  'rounded-md bg-accent-strong px-3 py-2 text-sm font-medium text-white hover:bg-accent-hover disabled:opacity-60'

/**
 * For someone locked out of their account: a single-use link to choose a new
 * password, handed over by hand (the site needs no SMTP for it).
 */
export function ResetLinkDialog({ user, onClose }: { user: AdminUser; onClose: () => void }) {
  const create = useResetLink()
  const url = create.data?.url
  return (
    <Modal title="Réinitialiser le mot de passe" onClose={onClose}>
      {url ? (
        <div className="space-y-3 text-sm">
          <p>
            Lien pour {user.email}, valable 24 heures et utilisable une seule fois. Transmettez-le
            par un canal sûr : il remplace le mot de passe et ferme ses sessions.
          </p>
          <LinkField url={url} label="Lien de réinitialisation" />
        </div>
      ) : (
        <div className="space-y-3 text-sm">
          <p>
            Créer un lien pour que {user.email} choisisse un nouveau mot de passe ? Un lien
            précédent cesse de fonctionner.
          </p>
          {create.isError && (
            <p role="alert" className="text-accent-fg">
              {create.error.message}
            </p>
          )}
          <button
            type="button"
            disabled={create.isPending}
            onClick={() => create.mutate(user.id)}
            className={PRIMARY}
          >
            Créer le lien
          </button>
        </div>
      )}
    </Modal>
  )
}

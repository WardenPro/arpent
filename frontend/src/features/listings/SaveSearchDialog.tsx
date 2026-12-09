import { useState } from 'react'
import { useSaveSearch } from '../../api/account'
import { Modal } from '../../components/Modal'

interface Props {
  query: string
  suggestedName: string
  onClose: () => void
}

/** « Sauvegarder » — names the current search; it then appears under « Recherches ». */
export function SaveSearchDialog({ query, suggestedName, onClose }: Props) {
  const save = useSaveSearch()
  const [name, setName] = useState(suggestedName.slice(0, 120))
  return (
    <Modal title="Sauvegarder la recherche" onClose={onClose}>
      <form
        className="space-y-3 text-sm"
        onSubmit={(e) => {
          e.preventDefault()
          save.mutate({ name: name.trim() || suggestedName, query }, { onSuccess: onClose })
        }}
      >
        <label className="block">
          <span className="text-muted">Nom</span>
          <input
            required
            maxLength={120}
            value={name}
            onChange={(e) => setName(e.target.value)}
            className="mt-1 w-full rounded-md border border-line bg-bg px-2.5 py-1.5"
          />
        </label>
        {save.isError && (
          <p role="alert" className="text-accent-fg">
            {save.error.message}
          </p>
        )}
        <button
          type="submit"
          disabled={save.isPending}
          className="rounded-md bg-accent-strong px-3 py-2 font-medium text-white hover:bg-accent-hover disabled:opacity-60"
        >
          Enregistrer
        </button>
      </form>
    </Modal>
  )
}

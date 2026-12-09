import { X } from 'lucide-react'
import type { Chip } from '../../api/client'

interface Props {
  chips: Chip[]
  onRemove: (chip: Chip) => void
  onClear: () => void
}

/** « Appartement × · La Ciotat × · Vue mer × » and « Tout effacer ». */
export function FilterChips({ chips, onRemove, onClear }: Props) {
  if (chips.length === 0) return null
  return (
    <ul aria-label="Filtres actifs" className="flex flex-wrap items-center gap-1.5">
      {chips.map((chip) => (
        <li key={`${chip.field}:${chip.value ?? ''}`}>
          <span className="inline-flex items-center gap-1 rounded-full border border-line bg-panel py-1 pr-1 pl-3 text-sm">
            {chip.label}
            <button
              type="button"
              onClick={() => onRemove(chip)}
              aria-label={`Retirer ${chip.label}`}
              className="rounded-full p-0.5 text-muted hover:bg-panel-hover hover:text-fg"
            >
              <X size={14} />
            </button>
          </span>
        </li>
      ))}
      <li>
        <button type="button" onClick={onClear} className="px-2 text-sm text-muted hover:text-fg">
          Tout effacer
        </button>
      </li>
    </ul>
  )
}

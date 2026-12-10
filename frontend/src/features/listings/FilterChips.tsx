import { X } from 'lucide-react'
import type { Chip } from '../../api/client'

interface Props {
  chips: Chip[]
  onRemove: (chip: Chip) => void
  onClear: () => void
  /** Over the map: « Tout effacer » gets a background of its own, and the pills a shadow. */
  floating?: boolean
  /** « Tout effacer » even without a pill (the place has its own line on the map). */
  alwaysClear?: boolean
}

/** « Appartement × · La Ciotat × · Vue mer × » and « Tout effacer ». */
export function FilterChips({
  chips,
  onRemove,
  onClear,
  floating = false,
  alwaysClear = false,
}: Props) {
  if (chips.length === 0 && !alwaysClear) return null
  return (
    <ul aria-label="Filtres actifs" className="flex flex-wrap items-center gap-1.5">
      {chips.map((chip) => (
        <li key={`${chip.field}:${chip.value ?? ''}`}>
          <span
            className={`inline-flex items-center gap-1 rounded-full border border-line py-1 pr-1 pl-3 text-sm ${floating ? 'bg-bg shadow' : 'bg-panel'}`}
          >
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
        <button
          type="button"
          onClick={onClear}
          className={
            floating
              ? 'rounded-full bg-bg/90 px-3 py-1 text-sm text-muted shadow hover:text-fg'
              : 'px-2 text-sm text-muted hover:text-fg'
          }
        >
          Tout effacer
        </button>
      </li>
    </ul>
  )
}

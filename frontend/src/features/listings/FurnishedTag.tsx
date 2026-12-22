import { furnishedLabel, type Furnished } from '../../lib/furnished'

/** « Meublé » or « Non meublé », in a neutral pill; nothing when the ad does not say. */
export function FurnishedTag({ furnished }: { furnished: Furnished }) {
  const label = furnishedLabel(furnished)
  if (!label) return null
  return (
    <span className="rounded-full border border-line bg-panel-hover px-2 py-0.5 text-xs font-medium text-fg">
      {label}
    </span>
  )
}

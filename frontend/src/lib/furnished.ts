/**
 * Furnished or not, as the API says it: `true`, `false`, or nothing when the
 * ad does not say. An unknown state is never shown as « Non meublé ».
 */
export type Furnished = boolean | null | undefined

/** « Meublé », « Non meublé »; nothing when unknown. */
export function furnishedLabel(furnished: Furnished): string | null {
  if (furnished == null) return null
  return furnished ? 'Meublé' : 'Non meublé'
}

/** A state as a form control and the URL hold it; '' for no choice. */
export type FurnishedChoice = '' | 'true' | 'false'

export const FURNISHED_CHOICES: [FurnishedChoice, string][] = [
  ['', 'Tous'],
  ['true', 'Meublé'],
  ['false', 'Non meublé'],
]

export function toChoice(furnished: Furnished): FurnishedChoice {
  if (furnished == null) return ''
  return furnished ? 'true' : 'false'
}

/** Anything but « true » and « false » is no choice. */
export function fromChoice(choice: string | null | undefined): boolean | undefined {
  if (choice === 'true') return true
  return choice === 'false' ? false : undefined
}

/** Whether the furnished homes come out no dearer than the others, when both figures are known. */
export function noDearer(furnished?: number | null, unfurnished?: number | null): boolean {
  // Nothing is let for 0: an unknown figure is never undercut.
  return furnished != null && furnished <= (unfurnished ?? 0)
}

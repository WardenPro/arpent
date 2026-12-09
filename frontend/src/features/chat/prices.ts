import type { ModelOut } from '../../api/client'

/**
 * A model's relative price, as the pickers show it: « gratuit » (self-hosted, or no price
 * in the file), then « $ », « $$ », « $$$ » for the cheapest to the dearest of the file.
 * The server sends the level, never the prices.
 */
export function priceLabel(level: number): string {
  return level <= 0 ? 'gratuit' : '$'.repeat(Math.min(level, 3))
}

/** A picker entry: the label, and its price when there is a choice to make. */
export function optionLabel(model: ModelOut, priced: boolean): string {
  return priced ? `${model.label} · ${priceLabel(model.price_level)}` : model.label
}

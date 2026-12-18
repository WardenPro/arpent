import type { DocumentCategory, DocumentOut } from '../../api/client'

const SIZE = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 1 })

export function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} o`
  if (bytes < 1024 * 1024) return `${SIZE.format(bytes / 1024)} Ko`
  return `${SIZE.format(bytes / 1024 / 1024)} Mo`
}

export const isImage = (doc: DocumentOut) => doc.media_type.startsWith('image/')

/** What the assistant can do with it, in a few words. */
export function readability(doc: DocumentOut): { ok: boolean; text: string } {
  if (isImage(doc)) return { ok: true, text: 'Image' }
  if (doc.error) return { ok: false, text: doc.error }
  if (doc.chars === 0) return { ok: false, text: 'Aucun texte lisible (document scanné ?)' }
  const pages = `${doc.pages} page${doc.pages > 1 ? 's' : ''}`
  return { ok: true, text: doc.truncated ? `${pages}, texte tronqué` : pages }
}

/** The knowledge base's shelves, in the page's order (`documents/categories.py`). */
export const CATEGORIES: { key: DocumentCategory; label: string; hint: string }[] = [
  { key: 'revenus', label: 'Revenus', hint: 'bulletins de salaire, avis d’imposition' },
  { key: 'financement', label: 'Financement', hint: 'offre de prêt, simulation, fiche d’emprunt' },
  { key: 'epargne', label: 'Épargne et banque', hint: 'relevés de compte, apport' },
  { key: 'bien', label: 'Bien immobilier', hint: 'compromis, diagnostics, copropriété' },
  { key: 'autre', label: 'Autres', hint: '' },
]

/** What the assistant keeps in mind, in a few words. */
export function memorySummary(docs: DocumentOut[]): string {
  const kept = docs.filter((d) => d.memory)
  if (!kept.length) return 'Aucun document en mémoire pour l’instant.'
  const pages = kept.reduce((n, d) => n + d.pages, 0)
  const s = kept.length > 1 ? 's' : ''
  return `${kept.length} document${s} en mémoire · ${pages} page${pages > 1 ? 's' : ''}`
}

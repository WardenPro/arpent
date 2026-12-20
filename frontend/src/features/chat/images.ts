import { useMutation, useQueryClient } from '@tanstack/react-query'
import type { DocumentOut, DocumentRef } from '../../api/client'
import { uploadDocument } from '../../api/documents'

/** What the models read, and the server keeps (`documents/store.py`). */
export const IMAGE_TYPES = ['image/png', 'image/jpeg', 'image/gif', 'image/webp']
/** The longest side sent: what the models see best, far below the server's 8000. */
export const MAX_SIDE = 1568
/** An image this light, already small and of a kept type, goes as it is (a GIF stays animated). */
export const KEEP_BYTES = 1.5 * 1024 * 1024
/** Below the server's 5 Mo: past it, the image is sent again as a JPEG. */
const MAX_BYTES = 4.5 * 1024 * 1024

export const isImageFile = (file: File) => file.type.startsWith('image/')

/** A chat's reference to a document, saying whether it is an image. */
export function toRef(doc: DocumentOut): DocumentRef {
  return { id: doc.id, name: doc.name, image: doc.media_type.startsWith('image/') }
}

/** « Image collée 14h05.png »: a pasted image has no name, or « image.png ». */
export function pastedName(file: File, at = new Date()): string {
  if (file.name && file.name !== 'image.png') return file.name
  const hh = String(at.getHours()).padStart(2, '0')
  const mm = String(at.getMinutes()).padStart(2, '0')
  return `Image collée ${hh}h${mm}.png`
}

function encode(canvas: HTMLCanvasElement, type: string, quality?: number): Promise<Blob | null> {
  return new Promise((resolve) => canvas.toBlob(resolve, type, quality))
}

const withSuffix = (name: string, type: string) =>
  name.replace(/\.[a-z0-9]+$/i, '') + (type === 'image/jpeg' ? '.jpg' : '.png')

/**
 * The image as it is sent: at most MAX_SIDE pixels a side, redrawn (which
 * drops its metadata, such as where a photo was taken). A browser that cannot
 * draw it sends it as it is, and the server says whether it takes it.
 */
export async function shrinkImage(file: File, name = file.name): Promise<File> {
  let bitmap: ImageBitmap
  try {
    // Throws too where the browser has no createImageBitmap.
    bitmap = await createImageBitmap(file)
  } catch {
    return new File([file], name, { type: file.type })
  }
  const scale = Math.min(1, MAX_SIDE / Math.max(bitmap.width, bitmap.height))
  if (scale === 1 && file.size <= KEEP_BYTES && IMAGE_TYPES.includes(file.type)) {
    bitmap.close()
    return new File([file], name, { type: file.type })
  }
  const canvas = document.createElement('canvas')
  canvas.width = Math.round(bitmap.width * scale)
  canvas.height = Math.round(bitmap.height * scale)
  const context = canvas.getContext('2d')
  if (!context) return new File([file], name, { type: file.type })
  context.drawImage(bitmap, 0, 0, canvas.width, canvas.height)
  bitmap.close()
  // A photo stays a JPEG; a screenshot a PNG (sharp text), unless too heavy.
  let type = file.type === 'image/jpeg' ? 'image/jpeg' : 'image/png'
  let blob = await encode(canvas, type, 0.9)
  if (!blob || blob.size > MAX_BYTES) {
    type = 'image/jpeg'
    blob = await encode(canvas, type, 0.85)
  }
  if (!blob) return new File([file], name, { type: file.type })
  return new File([blob], withSuffix(name, type), { type })
}

/**
 * A file for the chat. A PDF joins the documents; an image, shrunk first, stays
 * in its conversation and out of the Documents page, unless you ask the
 * assistant to keep it.
 */
export async function uploadForChat(file: File): Promise<DocumentOut> {
  if (!isImageFile(file)) return uploadDocument(file)
  return uploadDocument(await shrinkImage(file, pastedName(file)), { chatOnly: true })
}

/** `uploadForChat` as a mutation: the Documents page lists a new PDF. */
export function useUploadForChat() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: uploadForChat,
    onSuccess: () => void client.invalidateQueries({ queryKey: ['documents'] }),
  })
}

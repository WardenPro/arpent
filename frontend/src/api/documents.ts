import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ApiError,
  api,
  getCsrfToken,
  unwrap,
  type DocumentOut,
  type DocumentPatch,
  type Profile,
} from './client'

export const MAX_BYTES = 10 * 1024 * 1024

export function useDocuments({ enabled = true } = {}) {
  return useQuery({
    queryKey: ['documents'],
    enabled,
    queryFn: () => unwrap(api.GET('/api/v1/documents')),
  })
}

/**
 * A multipart POST: openapi-fetch would need a serializer for this one call.
 * `memory`: keep it for every conversation (knowledge base, lot 16).
 * `chatOnly`: an image pasted in a chat, which stays out of the Documents page.
 */
export async function uploadDocument(
  file: File,
  { memory = false, chatOnly = false } = {},
): Promise<DocumentOut> {
  // Checked here for a quick answer; the server checks again, by content.
  if (file.size > MAX_BYTES) throw new ApiError(413, 'fichier trop gros (10 Mo au plus)')
  const form = new FormData()
  form.append('file', file, file.name)
  form.append('memory', String(memory))
  if (chatOnly) form.append('chat_only', 'true')
  const origin = globalThis.location?.origin ?? ''
  const resp = await globalThis.fetch(`${origin}/api/v1/documents`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'X-CSRF-Token': getCsrfToken() },
    body: form,
  })
  const body = (await resp.json().catch(() => ({}))) as { detail?: unknown }
  if (!resp.ok) {
    const msg = typeof body.detail === 'string' ? body.detail : `Erreur ${resp.status}`
    throw new ApiError(resp.status, msg)
  }
  return body as DocumentOut
}

export function useUploadDocument({ memory = false } = {}) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (file: File) => uploadDocument(file, { memory }),
    onSuccess: () => void client.invalidateQueries({ queryKey: ['documents'] }),
  })
}

/** Memory on or off, category, note: what is left out stays as it is. */
export function useUpdateDocument() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({ id, ...patch }: DocumentPatch & { id: string }) =>
      unwrap(
        api.PATCH('/api/v1/documents/{doc_id}', {
          params: { path: { doc_id: id } },
          body: patch,
        }),
      ),
    onSuccess: () => void client.invalidateQueries({ queryKey: ['documents'] }),
  })
}

export function useDeleteDocument() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (id: string) => {
      const r = await api.DELETE('/api/v1/documents/{doc_id}', {
        params: { path: { doc_id: id } },
      })
      if (!r.response.ok) throw new Error('suppression refusée')
    },
    onSuccess: () => void client.invalidateQueries({ queryKey: ['documents'] }),
  })
}

export const fileUrl = (id: string) => `/api/v1/documents/${encodeURIComponent(id)}/file`

export const PROFILE = ['me', 'profile'] as const
/** As the server cuts it (`ProfileIn`). */
export const PROFILE_MAX = 4000

/** « Mon profil » : what the assistant knows of you in every conversation. */
export function useProfile() {
  return useQuery({ queryKey: PROFILE, queryFn: () => unwrap(api.GET('/api/v1/me/profile')) })
}

export function useSaveProfile() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (text: string): Promise<Profile> =>
      unwrap(api.PUT('/api/v1/me/profile', { body: { text } })),
    onSuccess: (saved) => client.setQueryData(PROFILE, saved),
  })
}

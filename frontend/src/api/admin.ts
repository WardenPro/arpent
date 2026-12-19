import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap, type BrightDataIn, type BrightDataKind, type UserPatch } from './client'

const USERS = ['admin', 'users'] as const
const INVITES = ['admin', 'invites'] as const

export function useAdminUsers() {
  return useQuery({ queryKey: USERS, queryFn: () => unwrap(api.GET('/api/v1/admin/users')) })
}

export function useEditUser() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({ id, body }: { id: string; body: UserPatch }) =>
      unwrap(
        api.PATCH('/api/v1/admin/users/{user_id}', { params: { path: { user_id: id } }, body }),
      ),
    onSuccess: () => void client.invalidateQueries({ queryKey: USERS }),
  })
}

export function useDeleteUser() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (id: string) => {
      const r = await api.DELETE('/api/v1/admin/users/{user_id}', {
        params: { path: { user_id: id } },
      })
      if (!r.response.ok) throw new Error('suppression refusée')
    },
    onSuccess: () => void client.invalidateQueries({ queryKey: USERS }),
  })
}

/** A single-use link to set a new password (24 h), handed over by hand. */
export function useResetLink() {
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(
        api.POST('/api/v1/admin/users/{user_id}/reset-link', {
          params: { path: { user_id: id } },
        }),
      ),
  })
}

export function usePendingInvites() {
  return useQuery({ queryKey: INVITES, queryFn: () => unwrap(api.GET('/api/v1/admin/invites')) })
}

export function useRevokeInvite() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (id: string) => {
      const r = await api.DELETE('/api/v1/admin/invites/{invite_id}', {
        params: { path: { invite_id: id } },
      })
      if (!r.response.ok) throw new Error('révocation refusée')
    },
    onSuccess: () => void client.invalidateQueries({ queryKey: INVITES }),
  })
}

/** Providers, MCP, databases, BrightData: checked when the page opens. */
export function useServiceStatus() {
  return useQuery({
    queryKey: ['admin', 'status'],
    queryFn: () => unwrap(api.GET('/api/v1/admin/status')),
  })
}

/** Give a configured model its provider's new slug; the status comes back fresh. */
export function useRenameModel() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (body: { model: string; name: string; label?: string; vision?: boolean }) =>
      unwrap(api.PUT('/api/v1/admin/providers/model', { body })),
    onSuccess: (status) => client.setQueryData(['admin', 'status'], status),
  })
}

export function useTestProvider() {
  return useMutation({
    mutationFn: (model: string) =>
      unwrap(api.POST('/api/v1/admin/providers/test', { body: { model } })),
  })
}

const BRIGHTDATA = ['admin', 'brightdata'] as const

/** Which BrightData credentials are set, and where from: never a secret in full. */
export function useBrightData() {
  return useQuery({
    queryKey: BRIGHTDATA,
    queryFn: () => unwrap(api.GET('/api/v1/admin/brightdata')),
  })
}

/** Only the fields the admin changed; an empty string clears one. */
export function useSaveBrightData() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (body: BrightDataIn) => unwrap(api.PUT('/api/v1/admin/brightdata', { body })),
    onSuccess: (data) => {
      client.setQueryData(BRIGHTDATA, data)
      void client.invalidateQueries({ queryKey: ['admin', 'status'] })
    },
  })
}

/** One real, billed request through that backend. */
export function useTestBrightData() {
  return useMutation({
    mutationFn: (kind: BrightDataKind) =>
      unwrap(api.POST('/api/v1/admin/brightdata/test', { body: { kind } })),
  })
}

/** What the assistant spent over the last `days`: per agent, and per recent run. */
export function useSpend(days: number) {
  return useQuery({
    queryKey: ['admin', 'usage', days],
    queryFn: () => unwrap(api.GET('/api/v1/admin/usage', { params: { query: { days } } })),
  })
}

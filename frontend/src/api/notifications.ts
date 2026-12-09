import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from './client'

const KEY = ['notifications'] as const
// The worker passes every 15 min by default; a minute keeps the badge current
// without a socket.
const POLL_MS = 60_000

export function useNotifications() {
  return useQuery({
    queryKey: KEY,
    queryFn: () => unwrap(api.GET('/api/v1/notifications')),
    refetchInterval: POLL_MS,
  })
}

/** Marks `ids` as read, or every notification when `ids` is omitted. */
export function useMarkRead() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (ids?: number[]) =>
      unwrap(api.POST('/api/v1/notifications/read', { body: ids ? { ids } : {} })),
    onSuccess: (fresh) => client.setQueryData(KEY, fresh),
  })
}

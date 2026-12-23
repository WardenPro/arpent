import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap, type AgentInput, type AgentPatch } from './client'

export function useAgents({ enabled = true }: { enabled?: boolean } = {}) {
  return useQuery({
    queryKey: ['agents'],
    enabled,
    queryFn: () => unwrap(api.GET('/api/v1/agents')),
  })
}

export function useAgent(id: string | null | undefined) {
  return useQuery({
    queryKey: ['agent', id],
    enabled: !!id,
    queryFn: () =>
      unwrap(api.GET('/api/v1/agents/{agent_id}', { params: { path: { agent_id: id ?? '' } } })),
  })
}

/** What an agent may be given: never a paid or machine-touching tool. */
export function useAgentTools() {
  return useQuery({
    queryKey: ['agent-tools'],
    queryFn: () => unwrap(api.GET('/api/v1/assistant/tools')),
    staleTime: 10 * 60_000,
  })
}

function useInvalidate() {
  const client = useQueryClient()
  return () => void client.invalidateQueries({ queryKey: ['agents'] })
}

export function useCreateAgent() {
  const done = useInvalidate()
  return useMutation({
    mutationFn: (body: AgentInput) => unwrap(api.POST('/api/v1/agents', { body })),
    onSuccess: done,
  })
}

export function useUpdateAgent() {
  const done = useInvalidate()
  return useMutation({
    mutationFn: ({ id, body }: { id: string; body: AgentPatch }) =>
      unwrap(api.PATCH('/api/v1/agents/{agent_id}', { params: { path: { agent_id: id } }, body })),
    onSuccess: done,
  })
}

export function useDeleteAgent() {
  const done = useInvalidate()
  return useMutation({
    mutationFn: async (id: string) => {
      const r = await api.DELETE('/api/v1/agents/{agent_id}', {
        params: { path: { agent_id: id } },
      })
      if (!r.response.ok) throw new Error('suppression refusée')
    },
    onSuccess: done,
  })
}

import type { Agent, AgentInput } from '../../api/client'

/** The form's state: `allTools` stands for `tools: null` (every free tool). */
export type AgentDraft = AgentInput & { allTools: boolean }

export function draftOf(agent?: Agent): AgentDraft {
  return {
    name: agent?.name ?? '',
    description: agent?.description ?? '',
    instructions: agent?.instructions ?? '',
    tools: agent?.tools ?? [],
    allTools: agent ? agent.tools == null : false,
    model: agent?.model ?? '',
  }
}

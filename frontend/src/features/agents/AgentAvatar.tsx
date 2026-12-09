import type { Agent } from '../../api/client'

/** The coloured initials of the captures' agent list (« AF », « AC »…). */
export function AgentAvatar({
  agent,
  size = 'md',
}: {
  agent: Pick<Agent, 'initials' | 'color'>
  size?: 'sm' | 'md'
}) {
  const box = size === 'sm' ? 'h-5 w-5 text-[9px]' : 'h-9 w-9 text-xs'
  return (
    <span
      aria-hidden="true"
      className={`grid shrink-0 place-items-center rounded-full font-semibold text-white ${box}`}
      style={{ background: agent.color }}
    >
      {agent.initials}
    </span>
  )
}

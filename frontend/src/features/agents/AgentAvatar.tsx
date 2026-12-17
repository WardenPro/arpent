import type { Agent } from '../../api/client'

/** The coloured initials of the captures' agent list (« AF », « AC »…). */
export function AgentAvatar({
  agent,
  size = 'md',
}: {
  agent: Pick<Agent, 'initials' | 'color'>
  size?: 'sm' | 'list' | 'md' | 'lg'
}) {
  // Stryker disable ObjectLiteral,StringLiteral: sizes are the look only, no behaviour hangs on them
  const box = {
    sm: 'h-5 w-5 text-[9px]',
    list: 'h-7 w-7 text-[10px]',
    md: 'h-9 w-9 text-xs',
    lg: 'h-11 w-11 text-sm',
  }[size]
  // Stryker restore ObjectLiteral,StringLiteral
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

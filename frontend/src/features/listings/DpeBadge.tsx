/** Official DPE scale colours (A → G), with readable text on the light ones. */
const COLORS: Record<string, string> = {
  A: 'bg-[#009c6d] text-white',
  B: 'bg-[#52b153] text-white',
  C: 'bg-[#a5cc74] text-black',
  D: 'bg-[#f4e70f] text-black',
  E: 'bg-[#f0b50f] text-black',
  F: 'bg-[#eb8235] text-white',
  G: 'bg-[#d7221f] text-white',
}

export function DpeBadge({ value, className = '' }: { value?: string | null; className?: string }) {
  const letter = value?.toUpperCase()
  if (!letter || !COLORS[letter]) return null
  return (
    <span
      title={`Diagnostic de performance énergétique : ${letter}`}
      className={`inline-flex h-6 min-w-6 items-center justify-center rounded px-1.5 text-xs font-bold ${COLORS[letter]} ${className}`}
    >
      <span className="sr-only">DPE </span>
      {letter}
    </span>
  )
}

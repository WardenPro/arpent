// The front lines changed since a git base, as StrykerJS `--mutate` entries
// (`path:start-end`, relative to frontend/): StrykerJS has no "mutate the diff"
// option. Adapted from the verification-pipeline skill's changed-ranges.mjs, so
// that the repository (and its CI) stands on its own; scripts/mutate-diff.mjs
// (`npm run mutate:diff`) is the command that uses it.
//
// Covers committed and uncommitted changes, plus untracked files (listed whole).
import { execFileSync } from 'node:child_process'

// The code the coverage measures (vite.config.ts `coverage`): src/**/*.{ts,tsx}
// minus the tests, the test helpers, the type declarations and the bootstrap.
export function keep(file) {
  const parts = file.split('/')
  const name = parts.at(-1)
  return (
    parts[0] === 'src' &&
    (name.endsWith('.ts') || name.endsWith('.tsx')) &&
    !name.endsWith('.d.ts') &&
    !name.includes('.test.') &&
    parts[1] !== 'test' &&
    file !== 'src/main.tsx'
  )
}

const ESCAPES = {
  a: '\x07',
  b: '\b',
  t: '\t',
  n: '\n',
  v: '\v',
  f: '\f',
  r: '\r',
  '"': '"',
  '\\': '\\',
}

// The path of a `+++` line. git ends a path that has a space with a tab, and quotes
// one with a quote, a backslash or a control character, C-style (octal escapes are
// bytes of its UTF-8).
export function unquote(field) {
  const path = field.endsWith('\t') ? field.slice(0, -1) : field
  const quoted = /^"(.+)"$/.exec(path)
  if (!quoted) return path
  // One character per byte, for the octal escapes to rebuild the UTF-8 bytes.
  const bytes = Buffer.from(quoted[1]).toString('latin1')
  const plain = bytes.replace(/\\([0-7]{3}|.)/g, (_, e) =>
    e.length === 3 ? String.fromCharCode(parseInt(e, 8)) : ESCAPES[e],
  )
  return Buffer.from(plain, 'latin1').toString()
}

// New-side line ranges of the added or modified lines of `git diff -U0 --no-prefix`.
// A hunk lists its removed lines, then its added ones: counting the added ones is
// enough to know where it ends, and a line inside it is never read as a header.
export function parseDiff(text) {
  const ranges = []
  let file = ''
  let pending = 0 // added lines of the current hunk not read yet
  for (const line of text.split(/\r?\n/)) {
    if (pending > 0) {
      if (line.startsWith('+')) pending -= 1
      continue
    }
    if (line.startsWith('+++ ')) {
      file = unquote(line.slice(4))
      continue
    }
    const hunk = /^@@ -\S+ \+(\d+)(?:,(\d+))? @@/.exec(line)
    if (hunk) {
      const start = Number(hunk[1])
      pending = hunk[2] === undefined ? 1 : Number(hunk[2])
      if (pending > 0 && keep(file)) ranges.push({ file, start, end: start + pending - 1 })
    }
  }
  return ranges
}

export function git(args, cwd) {
  return execFileSync('git', ['-c', 'core.quotePath=false', ...args], {
    cwd,
    encoding: 'utf8',
    maxBuffer: 64 * 1024 * 1024,
  })
}

// The `--mutate` entries for the changes since `base` under `cwd` (frontend/),
// with paths relative to it.
export function changedRanges(base, { cwd = process.cwd(), run = git } = {}) {
  const diff = run(
    [
      'diff',
      '-U0',
      '--relative',
      '--no-prefix',
      '--no-color',
      '--no-ext-diff',
      '--no-renames',
      base,
      '--',
    ],
    cwd,
  )
  const entries = parseDiff(diff).map((r) => `${r.file}:${r.start}-${r.end}`)
  for (const file of run(['ls-files', '--others', '--exclude-standard'], cwd).split(/\r?\n/)) {
    if (keep(file)) entries.push(file)
  }
  return entries
}

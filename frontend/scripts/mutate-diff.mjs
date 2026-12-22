#!/usr/bin/env node
// Mutation testing of the front lines a branch changed: `npm run mutate:diff [-- <base>]`.
//   -- <base> --shard <i>/<n>   only the i-th of n parts of the changed ranges
//   -- <base> --plan            run nothing: how many parts the diff is worth, for the CI
// StrykerJS (stryker.config.mjs) mutates only the ranges of scripts/changed-ranges.mjs;
// every mutant left undetected (survived, or run by no test) fails the command, but one
// whose equivalence the code explains (the same behaviour for every input), on the
// line above it, with Stryker's own directive and a reason:
//   // Stryker disable next-line StringLiteral: the header name is case-insensitive
// Such a mutant is Ignored by Stryker, excused here and listed with its reason; a
// directive without a reason excuses nothing.
// Default base: the merge base with origin/main. Survivors go to the console (Stryker's
// clear-text report) and, on GitHub, to the run's summary.
// Exit codes: 0 nothing undetected but excused mutants (or nothing to mutate, as
// printed), 1 survivors,
// 2 git or Stryker error.
import { appendFileSync, realpathSync } from 'node:fs'
import { isAbsolute, relative } from 'node:path'
import { fileURLToPath } from 'node:url'
import { parseArgs } from 'node:util'
import { changedRanges, git } from './changed-ranges.mjs'

// How a diff is cut for the CI (--plan). A shard spends about two and a half minutes on
// the installation and Stryker's first run of the suite, then tests about 50 mutants a
// minute, and new code makes 0.8 mutants a line: 600 lines take it about 12 minutes.
const LINES_PER_SHARD = 600
const MAX_SHARDS = 4

const WHOLE = { index: 1, count: 1 }

// The heading of the report, which says which shard it is, if there are several.
const title = ({ index, count }) =>
  `### Mutation du diff (front)${count > 1 ? `, lot ${index}/${count}` : ''}\n\n`

// `2/3` as given to --shard.
export function parseShard(text) {
  const [, index, count] = (/^(\d+)\/(\d+)$/.exec(text) ?? []).map(Number)
  if (!(index >= 1 && index <= count)) {
    throw new Error(`--shard: expected I/N with 1 <= I <= N, not '${text}'`)
  }
  return { index, count }
}

// The lines of a `path:start-end` entry; 1 for a file listed whole (untracked: none in CI).
function size(entry) {
  const range = /:(\d+)-(\d+)$/.exec(entry)
  return range ? Number(range[2]) - Number(range[1]) + 1 : 1
}

// The entries of one shard: the largest first, each to the shard with the fewest lines so
// far. An entry is never cut: Stryker drops a mutant that no single range holds whole, so
// a statement across the cut would be tested by neither shard.
export function shardOf(entries, { index, count }) {
  const lines = Array(count).fill(0)
  const mine = new Set()
  for (const entry of entries.toSorted((a, b) => size(b) - size(a))) {
    const least = lines.indexOf(Math.min(...lines))
    lines[least] += size(entry)
    if (least === index - 1) mine.add(entry)
  }
  return entries.filter((entry) => mine.has(entry))
}

// The shards a diff is worth, as `i/n`: none without a changed line.
export function plan(entries) {
  const lines = entries.reduce((sum, entry) => sum + size(entry), 0)
  const count = Math.min(Math.ceil(lines / LINES_PER_SHARD), MAX_SHARDS, entries.length)
  return Array.from({ length: count }, (_, i) => `${i + 1}/${count}`)
}

// Stryker's reason for a mutant a directive without a reason disables.
export const NO_REASON = 'Ignored using a comment'

// A mutant disabled by a directive that says why.
const isExcused = (m) => m.status === 'Ignored' && !!m.statusReason && m.statusReason !== NO_REASON

// Stryker's undetected verdicts, and the mutants a directive disabled without saying
// why; Killed and Timeout are detected, compile and runtime errors are invalid mutants.
export function undetected(results) {
  return results.filter(
    (m) =>
      m.status === 'Survived' ||
      m.status === 'NoCoverage' ||
      (m.status === 'Ignored' && !isExcused(m)),
  )
}

// The mutants a directive disabled, with its reason.
export function excused(results) {
  return results.filter(isExcused)
}

// How the report names `base`: a full commit SHA, as `git merge-base` prints it, cut to
// 12 characters; a named ref (`origin/main`, a branch, `HEAD~1`) or a short SHA left whole.
export function baseLabel(base) {
  return /^[0-9a-f]{40}$/.test(base) ? base.slice(0, 12) : base
}

// A Markdown code span for any text, backticks included (a template literal).
export function code(text) {
  const longest = Math.max(0, ...(text.match(/`+/g) ?? []).map((run) => run.length))
  if (longest === 0) return `\`${text}\``
  const fence = '`'.repeat(longest + 1)
  return `${fence} ${text} ${fence}`
}

// Markdown for the run's summary on GitHub (in French, like the other ones).
// Paths are made relative to `cwd`, the front folder.
// `excused`: the mutants a directive disabled with a reason, listed with it.
export function summary(
  survivors,
  { base, total, cwd = process.cwd(), excused = [], shard = WHOLE },
) {
  const head =
    `${title(shard)}Base \`${baseLabel(base)}\` : ${total} mutants sur les lignes modifiées` +
    (shard.count > 1 ? ' de ce lot' : '')
  const item = (m, tail) => {
    const file = isAbsolute(m.fileName) ? relative(cwd, m.fileName) : m.fileName
    const { line, column } = m.location.start
    return `- \`${file}:${line}:${column}\` ${m.mutatorName} → ${code(m.replacement ?? '')} ${tail}`
  }
  const excusedPart =
    excused.length === 0
      ? ''
      : `\n${excused.length} mutant${excused.length > 1 ? 's' : ''} ` +
        `équivalent${excused.length > 1 ? 's' : ''}, justifié${excused.length > 1 ? 's' : ''} ` +
        `dans le code :\n\n${excused.map((m) => item(m, `: ${m.statusReason}`)).join('\n')}\n`
  if (survivors.length === 0) {
    const verdict = excused.length === 0 ? 'tous détectés' : 'aucun survivant non justifié'
    return `${head}, ${verdict}.\n${excusedPart}`
  }
  const plural = survivors.length > 1 ? 's' : ''
  const items = survivors.map((m) =>
    item(m, m.status === 'Ignored' ? '(Ignored, directive sans raison)' : `(${m.status})`),
  )
  return (
    `${head}, **${survivors.length} survivant${plural}** ` +
    "(à tuer par un test ou, s'il est équivalent, à justifier dans le code : " +
    `\`// Stryker disable next-line <Mutator>: <raison>\`) :\n\n${items.join('\n')}\n` +
    excusedPart
  )
}

// Stryker reads stryker.config.mjs; `mutate` replaces its globs.
export async function runStryker(mutate) {
  const { Stryker } = await import('@stryker-mutator/core')
  return new Stryker({ mutate }).runMutationTest()
}

// To the console and, on GitHub, to the run's summary.
export function report(text, { env = process.env, stdout = process.stdout } = {}) {
  stdout.write(`${text}\n`)
  if (env.GITHUB_STEP_SUMMARY) appendFileSync(env.GITHUB_STEP_SUMMARY, `${text}\n`)
}

// An output of the CI step, printed elsewhere.
export function output(name, value, { env = process.env, stdout = process.stdout } = {}) {
  const line = `${name}=${value}\n`
  stdout.write(line)
  if (env.GITHUB_OUTPUT) appendFileSync(env.GITHUB_OUTPUT, line)
}

const baseOf = (base, run, cwd) => base ?? run(['merge-base', 'HEAD', 'origin/main'], cwd).trim()

const nothing = (from, shard = WHOLE) =>
  `${title(shard)}Aucune ligne du front modifiée depuis \`${baseLabel(from)}\` : rien à muter.`

// --plan: the shards of the diff, as the JSON list a CI matrix reads. Needs only node.
export function planDiff(
  base,
  { cwd = process.cwd(), run = git, say = report, put = output } = {},
) {
  const from = baseOf(base, run, cwd)
  const entries = changedRanges(from, { cwd, run })
  if (entries.length === 0) say(nothing(from))
  put('shards', JSON.stringify(plan(entries)))
  return 0
}

export async function mutateDiff(
  base,
  { cwd = process.cwd(), run = git, stryker = runStryker, say = report, shard = WHOLE } = {},
) {
  const from = baseOf(base, run, cwd)
  const changed = changedRanges(from, { cwd, run })
  if (changed.length === 0) {
    say(nothing(from, shard))
    return 0
  }
  const entries = shardOf(changed, shard)
  if (entries.length === 0) {
    say(`${title(shard)}Aucune des lignes modifiées ne revient à ce lot : rien à muter.`)
    return 0
  }
  const results = await stryker(entries)
  const survivors = undetected(results)
  say(
    summary(survivors, {
      base: from,
      total: results.length,
      cwd,
      excused: excused(results),
      shard,
    }),
  )
  return survivors.length > 0 ? 1 : 0
}

// The command: its exit code, 2 when git or Stryker fails.
export async function cli(argv, { stderr = process.stderr, ...deps } = {}) {
  try {
    const { values, positionals } = parseArgs({
      args: argv,
      options: { plan: { type: 'boolean' }, shard: { type: 'string' } },
      allowPositionals: true,
    })
    const [base] = positionals
    if (values.plan) return planDiff(base, deps)
    const shard = values.shard === undefined ? WHOLE : parseShard(values.shard)
    return await mutateDiff(base, { ...deps, shard })
  } catch (error) {
    stderr.write(`mutate:diff failed: ${error.stack ?? error}\n`)
    return 2
  }
}

// True when node was started with this file (real paths: node resolves links in
// import.meta.url but keeps them in argv[1]).
export function isEntryPoint(url, script) {
  try {
    return realpathSync(fileURLToPath(url)) === realpathSync(script)
  } catch {
    return false // no script, e.g. `node -e`
  }
}

// Stryker disable all: the command line entry itself, which only runs as `npm run mutate:diff`.
if (isEntryPoint(import.meta.url, process.argv[1])) {
  process.exitCode = await cli(process.argv.slice(2))
}
// Stryker restore all

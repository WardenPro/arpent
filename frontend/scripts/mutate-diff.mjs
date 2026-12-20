#!/usr/bin/env node
// Mutation testing of the front lines a branch changed: `npm run mutate:diff [-- <base>]`.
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
import { changedRanges, git } from './changed-ranges.mjs'

const TITLE = '### Mutation du diff (front)\n\n'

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
export function summary(survivors, { base, total, cwd = process.cwd(), excused = [] }) {
  const head = `${TITLE}Base \`${baseLabel(base)}\` : ${total} mutants sur les lignes modifiées`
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

export async function mutateDiff(
  base,
  { cwd = process.cwd(), run = git, stryker = runStryker, say = report } = {},
) {
  const from = base ?? run(['merge-base', 'HEAD', 'origin/main'], cwd).trim()
  const entries = changedRanges(from, { cwd, run })
  if (entries.length === 0) {
    say(`${TITLE}Aucune ligne du front modifiée depuis \`${baseLabel(from)}\` : rien à muter.`)
    return 0
  }
  const results = await stryker(entries)
  const survivors = undetected(results)
  say(summary(survivors, { base: from, total: results.length, cwd, excused: excused(results) }))
  return survivors.length > 0 ? 1 : 0
}

// The command: its exit code, 2 when git or Stryker fails.
export async function cli(argv, { stderr = process.stderr, ...deps } = {}) {
  try {
    return await mutateDiff(argv[0], deps)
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

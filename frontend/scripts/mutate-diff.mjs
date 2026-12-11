#!/usr/bin/env node
// Mutation testing of the front lines a branch changed: `npm run mutate:diff [-- <base>]`.
// StrykerJS (stryker.config.mjs) mutates only the ranges of scripts/changed-ranges.mjs;
// every mutant left undetected (survived, or run by no test) fails the command.
// Default base: the merge base with origin/main. Survivors go to the console (Stryker's
// clear-text report) and, on GitHub, to the run's summary.
// Exit codes: 0 nothing undetected (or nothing to mutate, as printed), 1 survivors,
// 2 git or Stryker error.
import { appendFileSync, realpathSync } from 'node:fs'
import { isAbsolute, relative } from 'node:path'
import { fileURLToPath } from 'node:url'
import { changedRanges, git } from './changed-ranges.mjs'

const TITLE = '### Mutation du diff (front)\n\n'

// Stryker's undetected verdicts; Killed and Timeout are detected, compile and
// runtime errors are invalid mutants.
export function undetected(results) {
  return results.filter((m) => m.status === 'Survived' || m.status === 'NoCoverage')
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
export function summary(survivors, { base, total, cwd = process.cwd() }) {
  const head = `${TITLE}Base \`${base.slice(0, 12)}\` : ${total} mutants sur les lignes modifiées`
  if (survivors.length === 0) return `${head}, tous détectés.\n`
  const plural = survivors.length > 1 ? 's' : ''
  const items = survivors.map((m) => {
    const file = isAbsolute(m.fileName) ? relative(cwd, m.fileName) : m.fileName
    const { line, column } = m.location.start
    return `- \`${file}:${line}:${column}\` ${m.mutatorName} → ${code(m.replacement ?? '')} (${m.status})`
  })
  return (
    `${head}, **${survivors.length} survivant${plural}** ` +
    `(à tuer par un test, ou à justifier comme équivalent dans la PR) :\n\n${items.join('\n')}\n`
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
    say(`${TITLE}Aucune ligne du front modifiée depuis \`${from.slice(0, 12)}\` : rien à muter.`)
    return 0
  }
  const results = await stryker(entries)
  const survivors = undetected(results)
  say(summary(survivors, { base: from, total: results.length, cwd }))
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

import { existsSync, mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  cli,
  code,
  isEntryPoint,
  mutateDiff,
  report,
  runStryker,
  summary,
  undetected,
} from './mutate-diff.mjs'

const stryker = vi.hoisted(() => ({ options: [] }))
vi.mock('@stryker-mutator/core', () => ({
  Stryker: class {
    constructor(options) {
      stryker.options.push(options)
    }
    runMutationTest() {
      return Promise.resolve(['result'])
    }
  },
}))

const mutant = (status, line = 3) => ({
  id: `${status}-${line}`,
  fileName: 'src/lib/format.ts',
  mutatorName: 'ConditionalExpression',
  replacement: 'true',
  status,
  location: { start: { line, column: 5 }, end: { line, column: 9 } },
})

describe('undetected', () => {
  it('keeps the survivors and the mutants no test runs', () => {
    const results = ['Killed', 'Survived', 'Timeout', 'NoCoverage', 'CompileError', 'RuntimeError']
    expect(undetected(results.map((s) => mutant(s))).map((m) => m.status)).toEqual([
      'Survived',
      'NoCoverage',
    ])
  })
})

describe('code', () => {
  it.each([
    ['s * 86400', '`s * 86400`'],
    ['', '``'],
    ['`${a}`', '`` `${a}` ``'],
    ['x ``` y', '```` x ``` y ````'],
  ])('%s → %s', (text, expected) => {
    expect(code(text)).toBe(expected)
  })
})

describe('summary', () => {
  const base = '0123456789abcdef'

  it('lists each survivor with its place and its replacement', () => {
    const text = summary([mutant('Survived', 12)], { base, total: 7 })
    expect(text).toBe(
      '### Mutation du diff (front)\n\n' +
        'Base `0123456789ab` : 7 mutants sur les lignes modifiées, **1 survivant** ' +
        '(à tuer par un test, ou à justifier comme équivalent dans la PR) :\n\n' +
        '- `src/lib/format.ts:12:5` ConditionalExpression → `true` (Survived)\n',
    )
  })

  it('puts one survivor per line', () => {
    const text = summary([mutant('Survived', 1), mutant('NoCoverage', 2)], { base, total: 2 })
    expect(text).toContain('**2 survivants**')
    expect(text).toContain('(Survived)\n- `src/lib/format.ts:2:5`')
  })

  it('shows paths relative to the front folder', () => {
    const absolute = { ...mutant('NoCoverage', 4), fileName: '/repo/frontend/src/lib/format.ts' }
    const text = summary([absolute], { base, total: 1, cwd: '/repo/frontend' })
    expect(text).toContain('- `src/lib/format.ts:4:5` ConditionalExpression')
    expect(text).not.toContain('/repo')
  })

  it('keeps a replacement with backticks readable, or without one', () => {
    const literal = { ...mutant('Survived'), mutatorName: 'StringLiteral', replacement: '``' }
    expect(summary([literal], { base, total: 1 })).toContain('StringLiteral → ``` `` ``` (')
    const none = { ...mutant('Survived'), replacement: undefined }
    expect(summary([none], { base, total: 1 })).toContain('ConditionalExpression → `` (')
  })

  it('says so when nothing survives', () => {
    expect(summary([], { base, total: 7 })).toBe(
      '### Mutation du diff (front)\n\nBase `0123456789ab` : 7 mutants sur les lignes modifiées, tous détectés.\n',
    )
  })
})

describe('runStryker', () => {
  it('runs Stryker on the given ranges only', async () => {
    expect(await runStryker(['src/a.ts:1-2', 'src/b.ts'])).toEqual(['result'])
    expect(stryker.options).toEqual([{ mutate: ['src/a.ts:1-2', 'src/b.ts'] }])
  })
})

describe('report', () => {
  let dir
  afterEach(() => dir && rmSync(dir, { recursive: true, force: true }))
  const sink = () => {
    const written = []
    return { written, stdout: { write: (text) => written.push(text) } }
  }

  it('prints, and appends to the summary of a GitHub run', () => {
    dir = mkdtempSync(join(tmpdir(), 'mutate-diff-'))
    const file = join(dir, 'summary.md')
    const { written, stdout } = sink()
    report('one', { env: { GITHUB_STEP_SUMMARY: file }, stdout })
    report('two', { env: { GITHUB_STEP_SUMMARY: file }, stdout })
    expect(written).toEqual(['one\n', 'two\n'])
    expect(readFileSync(file, 'utf8')).toBe('one\ntwo\n')
  })

  it('only prints elsewhere', () => {
    const { written, stdout } = sink()
    report('one', { env: {}, stdout })
    expect(written).toEqual(['one\n'])
  })
})

const diff = '+++ src/lib/format.ts\n@@ -3 +3 @@\n-a\n+b\n'
const setup = (results, gitDiff = diff) => {
  const calls = { stryker: [], say: [], git: [] }
  const deps = {
    cwd: '/repo/frontend',
    run: (args) => {
      calls.git.push(args)
      if (args[0] === 'merge-base') return 'feedc0ffee0123456789\n'
      return args[0] === 'diff' ? gitDiff : ''
    },
    stryker: async (entries) => {
      calls.stryker.push(entries)
      return results
    },
    say: (text) => calls.say.push(text),
  }
  return { calls, deps }
}

describe('mutateDiff', () => {
  it('mutates the changed ranges and fails on a survivor', async () => {
    const { calls, deps } = setup([mutant('Killed'), mutant('Survived')])
    expect(await mutateDiff('abc123', deps)).toBe(1)
    expect(calls.stryker).toEqual([['src/lib/format.ts:3-3']])
    expect(calls.say.join('')).toContain('**1 survivant**')
  })

  it('passes when every mutant is detected', async () => {
    const { calls, deps } = setup([mutant('Killed'), mutant('Timeout')])
    expect(await mutateDiff('abc123', deps)).toBe(0)
    expect(calls.say.join('')).toContain('2 mutants')
  })

  it('skips Stryker, and says so, when no front line changed', async () => {
    const { calls, deps } = setup([], '')
    expect(await mutateDiff(undefined, deps)).toBe(0)
    expect(calls.stryker).toEqual([])
    expect(calls.say).toEqual([
      '### Mutation du diff (front)\n\nAucune ligne du front modifiée depuis `feedc0ffee01` : rien à muter.',
    ])
  })

  it('diffs against the merge base with origin/main by default', async () => {
    const { calls, deps } = setup([mutant('Killed')])
    await mutateDiff(undefined, deps)
    expect(calls.git[0]).toEqual(['merge-base', 'HEAD', 'origin/main'])
    expect(calls.git[1]).toContain('feedc0ffee0123456789')
  })
})

describe('cli', () => {
  const stderr = () => {
    const written = []
    return { written, stderr: { write: (text) => written.push(text) } }
  }

  it('exits with the result of the mutation', async () => {
    const { deps } = setup([mutant('Survived')])
    expect(await cli(['abc123'], deps)).toBe(1)
    expect(await cli(['abc123'], setup([mutant('Killed')]).deps)).toBe(0)
  })

  it('exits with 2, and says why, when git or Stryker fails', async () => {
    const { written, stderr: err } = stderr()
    const broken = {
      ...setup([]).deps,
      stderr: err,
      run: () => {
        throw new Error('no such ref')
      },
    }
    expect(await cli(['nope'], broken)).toBe(2)
    expect(written.join('')).toMatch(/^mutate:diff failed: Error: no such ref\n {4}at /)

    const thrown = { ...setup([]).deps, stderr: err, stryker: () => Promise.reject('down') }
    expect(await cli(['abc123'], thrown)).toBe(2)
    expect(written.at(-1)).toBe('mutate:diff failed: down\n')
  })
})

describe('isEntryPoint', () => {
  // Not `new URL(…, import.meta.url)`: under jsdom, URL resolves against its page.
  const script = join(dirname(fileURLToPath(import.meta.url)), 'mutate-diff.mjs')
  const url = pathToFileURL(script).href

  it('is true only for the script node was started with', () => {
    expect(isEntryPoint(url, script)).toBe(true)
    expect(isEntryPoint(url, fileURLToPath(import.meta.url))).toBe(false)
  })

  it('is false without a script, or with a missing one', () => {
    expect(isEntryPoint(url, undefined)).toBe(false)
    expect(existsSync('/no/such/script.mjs')).toBe(false)
    expect(isEntryPoint(url, '/no/such/script.mjs')).toBe(false)
  })
})

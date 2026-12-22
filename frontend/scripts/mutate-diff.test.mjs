import { existsSync, mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  baseLabel,
  cli,
  code,
  excused,
  isEntryPoint,
  NO_REASON,
  mutateDiff,
  output,
  parseShard,
  plan,
  planDiff,
  report,
  runStryker,
  shardOf,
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

const mutant = (status, line = 3, statusReason) => ({
  id: `${status}-${line}`,
  fileName: 'src/lib/format.ts',
  mutatorName: 'ConditionalExpression',
  replacement: 'true',
  status,
  statusReason,
  location: { start: { line, column: 5 }, end: { line, column: 9 } },
})
const why = 'the header name is case-insensitive'

describe('undetected', () => {
  it('keeps the survivors and the mutants no test runs', () => {
    const results = ['Killed', 'Survived', 'Timeout', 'NoCoverage', 'CompileError', 'RuntimeError']
    expect(undetected(results.map((s) => mutant(s))).map((m) => m.status)).toEqual([
      'Survived',
      'NoCoverage',
    ])
  })

  it('keeps a mutant a directive disabled without saying why', () => {
    const results = [
      mutant('Ignored', 3, NO_REASON),
      mutant('Ignored', 4),
      mutant('Ignored', 5, why),
    ]
    expect(undetected(results).map((m) => m.location.start.line)).toEqual([3, 4])
  })
})

describe('excused', () => {
  it('keeps the mutants a directive disabled with a reason', () => {
    const results = [
      mutant('Ignored', 3, why),
      mutant('Ignored', 4, NO_REASON),
      mutant('Ignored', 5, ''),
      mutant('Survived', 6, why),
      mutant('Killed', 7),
    ]
    expect(excused(results).map((m) => m.location.start.line)).toEqual([3])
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

const SHA = '0123456789abcdef0123456789abcdef01234567'
const MERGE_BASE = 'feedc0ffee0123456789feedc0ffee0123456789'

describe('baseLabel', () => {
  it.each([
    [SHA, '0123456789ab'], // a full SHA, as merge-base prints it
    ['origin/claude/mypy-tri', 'origin/claude/mypy-tri'], // a branch: never cut
    ['origin/main', 'origin/main'],
    ['HEAD~1', 'HEAD~1'],
    ['abc123', 'abc123'], // a short SHA, already short
    [SHA.slice(0, 39), SHA.slice(0, 39)], // hex, but not a whole SHA
    [`${SHA}8`, `${SHA}8`],
    [`x${SHA}`, `x${SHA}`],
    ['0123456789abcdef0123456789abcdef0123456g', '0123456789abcdef0123456789abcdef0123456g'],
  ])('names %s as %s', (base, label) => {
    expect(baseLabel(base)).toBe(label)
  })
})

describe('summary', () => {
  const base = SHA

  it('lists each survivor with its place and its replacement', () => {
    const text = summary([mutant('Survived', 12)], { base, total: 7 })
    expect(text).toBe(
      '### Mutation du diff (front)\n\n' +
        'Base `0123456789ab` : 7 mutants sur les lignes modifiées, **1 survivant** ' +
        "(à tuer par un test ou, s'il est équivalent, à justifier dans le code : " +
        '`// Stryker disable next-line <Mutator>: <raison>`) :\n\n' +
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

  it('lists the excused mutants with their reason', () => {
    const text = summary([], { base, total: 7, excused: [mutant('Ignored', 12, why)] })
    expect(text).toBe(
      '### Mutation du diff (front)\n\n' +
        'Base `0123456789ab` : 7 mutants sur les lignes modifiées, aucun survivant non justifié.\n' +
        '\n1 mutant équivalent, justifié dans le code :\n\n' +
        '- `src/lib/format.ts:12:5` ConditionalExpression → `true` : ' +
        'the header name is case-insensitive\n',
    )
  })

  it('lists the survivors, then the excused', () => {
    const two = [mutant('Ignored', 1, why), mutant('Ignored', 2, why)]
    const text = summary([mutant('Ignored', 9, NO_REASON)], { base, total: 3, excused: two })
    expect(text).toContain('**1 survivant**')
    expect(text).toContain(
      '`src/lib/format.ts:9:5` ConditionalExpression → `true` (Ignored, directive sans raison)',
    )
    expect(text).toContain('\n2 mutants équivalents, justifiés dans le code :\n')
    expect(text.indexOf(':9:5')).toBeLessThan(text.indexOf(':1:5'))
  })

  it('says which shard it is', () => {
    const shard = { index: 2, count: 3 }
    expect(summary([], { base, total: 7, shard })).toBe(
      '### Mutation du diff (front), lot 2/3\n\n' +
        'Base `0123456789ab` : 7 mutants sur les lignes modifiées de ce lot, tous détectés.\n',
    )
  })

  it('names a branch base whole', () => {
    expect(summary([], { base: 'origin/claude/mypy-tri', total: 7 })).toMatch(
      /^### Mutation du diff \(front\)\n\nBase `origin\/claude\/mypy-tri` : 7 mutants/,
    )
  })

  it('says so when nothing survives', () => {
    expect(summary([], { base, total: 7 })).toBe(
      '### Mutation du diff (front)\n\nBase `0123456789ab` : 7 mutants sur les lignes modifiées, tous détectés.\n',
    )
  })
})

describe('shards', () => {
  const entries = [
    ...['a.ts:1-10', 'a.ts:20-20', 'b.ts:5-304', 'c.ts:1-280', 'c.ts:400-420', 'd.ts:7-40'],
    'new.ts',
  ]
  const parts = (count, list = entries) =>
    Array.from({ length: count }, (_, i) => shardOf(list, { index: i + 1, count }))

  it.each([1, 2, 3, 7, 9])('cut in %i, hold every range whole, once', (count) => {
    const cut = parts(count)
    expect(cut.flat().toSorted()).toEqual(entries.toSorted())
    expect(parts(count)).toEqual(cut)
  })

  it('have about as many lines each, in the order of the diff', () => {
    expect(parts(2)).toEqual([
      ['a.ts:20-20', 'b.ts:5-304', 'c.ts:400-420', 'new.ts'],
      ['a.ts:1-10', 'c.ts:1-280', 'd.ts:7-40'],
    ])
  })

  it('leave the last ones empty when there are more shards than ranges', () => {
    expect(parts(3, ['a.ts:1-2'])).toEqual([['a.ts:1-2'], [], []])
  })

  it.each([
    [[], []],
    [['a.ts:1-600'], ['1/1']],
    [
      ['a.ts:1-600', 'b.ts:3-3'],
      ['1/2', '2/2'],
    ],
    [['a.ts:1-9000'], ['1/1']], // a range is never cut
    [Array.from({ length: 9 }, (_, i) => `f${i}.ts:1-900`), ['1/4', '2/4', '3/4', '4/4']],
  ])('planned for %j: %j', (list, shards) => {
    expect(plan(list)).toEqual(shards)
  })

  it('are read as they are written', () => {
    expect(parseShard('2/12')).toEqual({ index: 2, count: 12 })
  })

  it.each(['', '2', '0/3', '4/3', '0/0', '-1/3', '1/3x', 'x1/3', 'a/b'])('refuse %j', (text) => {
    expect(() => parseShard(text)).toThrow(`--shard: expected I/N with 1 <= I <= N, not '${text}'`)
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

describe('output', () => {
  let dir
  afterEach(() => dir && rmSync(dir, { recursive: true, force: true }))

  it('prints, and appends to the outputs of a GitHub step', () => {
    dir = mkdtempSync(join(tmpdir(), 'mutate-diff-'))
    const file = join(dir, 'output')
    const written = []
    const stdout = { write: (text) => written.push(text) }
    output('a', '1', { env: { GITHUB_OUTPUT: file }, stdout })
    output('b', '2', { env: { GITHUB_OUTPUT: file }, stdout })
    output('c', '3', { env: {}, stdout })
    expect(written).toEqual(['a=1\n', 'b=2\n', 'c=3\n'])
    expect(readFileSync(file, 'utf8')).toBe('a=1\nb=2\n')
  })
})

const diff = '+++ src/lib/format.ts\n@@ -3 +3 @@\n-a\n+b\n'
const setup = (results, gitDiff = diff) => {
  const calls = { stryker: [], say: [], git: [], put: [] }
  const deps = {
    cwd: '/repo/frontend',
    run: (args) => {
      calls.git.push(args)
      if (args[0] === 'merge-base') return `${MERGE_BASE}\n`
      return args[0] === 'diff' ? gitDiff : ''
    },
    stryker: async (entries) => {
      calls.stryker.push(entries)
      return results
    },
    say: (text) => calls.say.push(text),
    put: (...output) => calls.put.push(output),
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

  it('passes when the only undetected mutants are excused', async () => {
    const { calls, deps } = setup([mutant('Killed'), mutant('Ignored', 3, why)])
    expect(await mutateDiff('abc123', deps)).toBe(0)
    expect(calls.say.join('')).toContain('1 mutant équivalent, justifié dans le code')
  })

  it('fails on a directive without a reason', async () => {
    const { deps } = setup([mutant('Ignored', 3, NO_REASON)])
    expect(await mutateDiff('abc123', deps)).toBe(1)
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

  it('names a branch base whole when no front line changed', async () => {
    const { calls, deps } = setup([], '')
    expect(await mutateDiff('origin/claude/mypy-tri', deps)).toBe(0)
    expect(calls.say).toEqual([
      '### Mutation du diff (front)\n\nAucune ligne du front modifiée depuis `origin/claude/mypy-tri` : rien à muter.',
    ])
  })

  it('diffs against the merge base with origin/main by default', async () => {
    const { calls, deps } = setup([mutant('Killed')])
    await mutateDiff(undefined, deps)
    expect(calls.git[0]).toEqual(['merge-base', 'HEAD', 'origin/main'])
    expect(calls.git[1]).toContain(MERGE_BASE)
  })
})

describe('a shard of the diff', () => {
  const two = `${diff}@@ -9 +9,2 @@\n-a\n+b\n+c\n`

  it('mutates its own ranges and says which shard it is', async () => {
    const { calls, deps } = setup([mutant('Killed')], two)
    expect(await cli(['abc123', '--shard', '1/2'], deps)).toBe(0)
    expect(await cli(['--shard=2/2', 'abc123'], deps)).toBe(0)
    expect(calls.stryker).toEqual([['src/lib/format.ts:9-10'], ['src/lib/format.ts:3-3']])
    expect(calls.say.map((text) => text.split('\n')[0])).toEqual([
      '### Mutation du diff (front), lot 1/2',
      '### Mutation du diff (front), lot 2/2',
    ])
  })

  it('fails on its survivor', async () => {
    const { deps } = setup([mutant('Survived')], two)
    expect(await cli(['abc123', '--shard', '2/2'], deps)).toBe(1)
  })

  it('never starts Stryker without a range', async () => {
    const { calls, deps } = setup([])
    expect(await cli(['abc123', '--shard', '2/2'], deps)).toBe(0)
    expect(calls.stryker).toEqual([])
    expect(calls.say).toEqual([
      '### Mutation du diff (front), lot 2/2\n\nAucune des lignes modifiées ne revient à ce lot : rien à muter.',
    ])
  })
})

describe('--plan', () => {
  it('gives the shards and runs nothing', async () => {
    const { calls, deps } = setup([], diff + diff.replace('+3 @@', '+3,601 @@'))
    expect(await cli(['abc123', '--plan'], deps)).toBe(0)
    expect(calls.put).toEqual([['shards', '["1/2","2/2"]']])
    expect(calls.git[0]).toContain('abc123')
    expect([...calls.stryker, ...calls.say]).toEqual([])
  })

  it('has no shard, and says so, when no front line changed', () => {
    const { calls, deps } = setup([], '')
    expect(planDiff(undefined, deps)).toBe(0)
    expect(calls.put).toEqual([['shards', '[]']])
    expect(calls.say).toEqual([
      '### Mutation du diff (front)\n\nAucune ligne du front modifiée depuis `feedc0ffee01` : rien à muter.',
    ])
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

    expect(await cli(['abc123', '--shard', '3/2'], { ...setup([]).deps, stderr: err })).toBe(2)
    expect(written.at(-1)).toMatch(/^mutate:diff failed: Error: --shard: expected I\/N/)
    expect(await cli(['abc123', '--typo'], { ...setup([]).deps, stderr: err })).toBe(2)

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

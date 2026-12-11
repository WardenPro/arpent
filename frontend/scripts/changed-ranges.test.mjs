import { execFileSync } from 'node:child_process'
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, describe, expect, it } from 'vitest'
import { changedRanges, keep, parseDiff, unquote } from './changed-ranges.mjs'

const lines = (...l) => l.join('\n') + '\n'

describe('parseDiff', () => {
  it('gives the new-side lines of each hunk', () => {
    const diff = lines(
      'diff --git src/lib/format.ts src/lib/format.ts',
      '--- src/lib/format.ts',
      '+++ src/lib/format.ts',
      '@@ -10,2 +10,3 @@ export function price() {',
      '-  a',
      '-  b',
      '+  a2',
      '+  b2',
      '+  c2',
      '@@ -40 +41 @@',
      '-  x',
      '+  y',
    )
    expect(parseDiff(diff)).toEqual([
      { file: 'src/lib/format.ts', start: 10, end: 12 },
      { file: 'src/lib/format.ts', start: 41, end: 41 },
    ])
  })

  it('reads hunks of ten lines and more', () => {
    const added = Array.from({ length: 12 }, (_, i) => `+line ${i}`)
    const diff = lines(
      '+++ src/a.ts',
      '@@ -100,11 +120,12 @@',
      ...added,
      '+++ src/b.ts',
      '@@ -1 +1 @@',
      '+b',
    )
    expect(parseDiff(diff)).toEqual([
      { file: 'src/a.ts', start: 120, end: 131 },
      { file: 'src/b.ts', start: 1, end: 1 },
    ])
  })

  it('skips pure deletions and deleted files, keeps new files', () => {
    const diff = lines(
      '--- src/a.ts',
      '+++ src/a.ts',
      '@@ -5,2 +4,0 @@',
      '-  gone',
      '-  gone too',
      '--- src/old.ts',
      '+++ /dev/null',
      '@@ -1 +0,0 @@',
      '-x',
      '--- /dev/null',
      '+++ src/new.tsx',
      '@@ -0,0 +1,2 @@',
      '+a',
      '+b',
    )
    expect(parseDiff(diff)).toEqual([{ file: 'src/new.tsx', start: 1, end: 2 }])
  })

  it('reads hunk lines that look like headers as content', () => {
    // A removed "-- note" and an added "++ src/other.ts" print as headers would;
    // "\ No newline at end of file" follows the last removed line.
    const diff = lines(
      '--- src/a.ts',
      '+++ src/a.ts',
      '@@ -3,2 +3,2 @@',
      '--- note',
      '-@@ -1 +1 @@',
      '\\ No newline at end of file',
      '+x',
      '+++ src/other.ts',
      '\\ No newline at end of file',
      '@@ -9 +9 @@',
      '-a',
      '+b',
      // A pure deletion: nothing to count, its removed lines are read as headers.
      '@@ -20 +19,0 @@',
      "-  const header = '@@ -1 +1,2 @@'",
    )
    expect(parseDiff(diff)).toEqual([
      { file: 'src/a.ts', start: 3, end: 4 },
      { file: 'src/a.ts', start: 9, end: 9 },
    ])
  })

  it('drops files out of scope', () => {
    const hunk = (path) => [`+++ ${path}`, '@@ -1 +1 @@', '-a', '+b']
    const diff = lines(...hunk('src/a.test.ts'), ...hunk('vite.config.ts'), ...hunk('src/b.ts'))
    expect(parseDiff(diff)).toEqual([{ file: 'src/b.ts', start: 1, end: 1 }])
  })
})

describe('unquote', () => {
  // What git prints (core.quotePath=false): a tab after a path with a space, C-style
  // quotes around one with a quote, a backslash or a control character.
  it.each([
    ['src/a b.ts\t', 'src/a b.ts'],
    ['"src/q\\"t.ts"', 'src/q"t.ts'],
    ['"src/a \\\\b.ts"\t', 'src/a \\b.ts'],
    ['"src/\\a\\b\\t\\n\\v\\f\\r\\303\\251é.ts"', 'src/\x07\b\t\n\v\f\réé.ts'],
    ['"src/"', 'src/'],
    ['"', '"'],
    ['src/a.ts', 'src/a.ts'],
  ])('%j → %j', (field, path) => {
    expect(unquote(field)).toBe(path)
  })

  it('is applied to the paths of the diff', () => {
    const diff = lines('+++ src/a b.ts\t', '@@ -1 +1 @@', '-a', '+b')
    expect(parseDiff(diff)).toEqual([{ file: 'src/a b.ts', start: 1, end: 1 }])
  })
})

describe('keep', () => {
  it.each([
    ['src/lib/format.ts', true],
    ['src/App.tsx', true],
    ['src/features/chat/ChatPage.tsx', true],
    ['src/features/test/helpers.ts', true],
    ['src/lib/format.test.ts', false],
    ['src/App.test.tsx', false],
    ['src/test/utils.tsx', false],
    ['src/main.tsx', false],
    ['src/api/schema.d.ts', false],
    ['src/styles.css', false],
    ['src/data.tsv', false],
    ['src', false],
    ['e2e/chat.spec.ts', false],
    ['scripts/changed-ranges.mjs', false],
    ['vite.config.ts', false],
    ['lib/src/x.ts', false],
  ])('%s → %s', (file, expected) => {
    expect(keep(file)).toBe(expected)
  })
})

describe('changedRanges', () => {
  let repo
  const git = (...args) =>
    execFileSync('git', ['-c', 'user.name=t', '-c', 'user.email=t@t', ...args], {
      cwd: repo,
      encoding: 'utf8',
    })
  afterEach(() => rmSync(repo, { recursive: true, force: true }))

  it('covers commits, edits and new files, relative to the front folder', () => {
    repo = mkdtempSync(join(tmpdir(), 'changed-ranges-'))
    mkdirSync(join(repo, 'frontend', 'src'), { recursive: true })
    writeFileSync(join(repo, 'frontend', 'src', 'a.ts'), 'a\nb\nc\n')
    writeFileSync(join(repo, 'frontend', 'src', 'b.ts'), 'x\n')
    writeFileSync(join(repo, 'frontend', 'src', 'c d.ts'), 'c\n')
    writeFileSync(join(repo, 'outside.ts'), 'o\n')
    git('init', '-q', '-b', 'main')
    git('config', 'diff.mnemonicPrefix', 'true') // a user's config: c/ and w/
    git('add', '.')
    git('commit', '-q', '-m', 'base')
    const base = git('rev-parse', 'HEAD').trim()

    writeFileSync(join(repo, 'frontend', 'src', 'a.ts'), 'a\nB\nc\n')
    git('commit', '-q', '-am', 'committed')
    writeFileSync(join(repo, 'frontend', 'src', 'b.ts'), 'x\ny\nz\n') // uncommitted
    writeFileSync(join(repo, 'frontend', 'src', 'c d.ts'), 'c\nd\n') // a space: git adds a tab
    writeFileSync(join(repo, 'frontend', 'src', 'new.ts'), 'n\n') // untracked
    writeFileSync(join(repo, 'frontend', 'src', 'new.test.ts'), 't\n')
    writeFileSync(join(repo, 'outside.ts'), 'o\np\n')
    writeFileSync(join(repo, 'src.ts'), 's\n')

    expect(changedRanges(base, { cwd: join(repo, 'frontend') })).toEqual([
      'src/a.ts:2-2',
      'src/b.ts:2-3',
      'src/c d.ts:2-2',
      'src/new.ts',
    ])
  })
})

// StrykerJS, for the mutation of the changed lines: `npm run mutate:diff`
// (scripts/mutate-diff.mjs) passes them as `mutate`.
/** @type {import('@stryker-mutator/api/core').PartialStrykerOptions} */
export default {
  testRunner: 'vitest',
  plugins: ['@stryker-mutator/vitest-runner'],
  reporters: ['clear-text', 'progress'],
  // Any undetected mutant fails the run: kill it with a test, or argue in the PR
  // that it is equivalent.
  thresholds: { high: 100, low: 100, break: 100 },
}

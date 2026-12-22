import test from 'node:test'
import assert from 'node:assert/strict'
import { formatNumber, formatPercent, formatPoints, formatSignedPercent } from '../src/lib/format.ts'

test('unavailable values stay distinct from measured zero and display-only rounding', () => {
  for (const format of [formatNumber, formatPercent, formatPoints, formatSignedPercent]) {
    assert.equal(format(null), '—')
    assert.equal(format(undefined), '—')
    assert.equal(format(NaN), '—')
    assert.equal(format(-1e-10), format(0))
    assert.notEqual(format(0), '—')
  }
  assert.equal(formatSignedPercent(1.234), '+%1,23')
  assert.equal(formatSignedPercent(-1.234), '−%1,23')
  assert.equal(formatPoints(-1.234), '−1,23 puan')
})

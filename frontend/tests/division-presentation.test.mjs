import test from 'node:test'
import assert from 'node:assert/strict'
import { divisionComparison } from '../src/services/divisionPresentation.ts'

const row = (code, monthly, contribution, coverage) => ({
  code, monthly_inflation_pct: monthly, contribution_pp: contribution, coverage_pct: coverage,
})

test('division comparison uses one symmetric scale and retains missing vs measured zero', () => {
  const rows = [row('01', -6, 0.01, 90), row('02', 3, -0.03, 75),
    row('03', null, null, 0), row('04', 0, 0, 100)]
  assert.deepEqual(divisionComparison(rows, 'monthly_inflation_pct').map(({ row, value, width }) =>
    [row.code, value, width]), [['02', 3, 25], ['04', 0, 0], ['01', -6, 50], ['03', null, 0]])
  assert.deepEqual(divisionComparison(rows, 'contribution_pp').map(({ row }) => row.code), ['01', '04', '02', '03'])
  assert.deepEqual(divisionComparison(rows, 'coverage_pct').map(({ row }) => row.code), ['04', '01', '02', '03'])
  assert.deepEqual(rows.map(({ code }) => code), ['01', '02', '03', '04'])
})

test('zero-only and missing-only windows never divide by zero', () => {
  for (const values of [[0, null], [null, null]]) {
    const rows = values.map((value, index) => row(String(index), value, null, null))
    assert.ok(divisionComparison(rows, 'monthly_inflation_pct').every(({ width }) => width === 0))
  }
})

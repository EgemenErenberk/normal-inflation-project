import test from 'node:test'
import assert from 'node:assert/strict'
import { categoryChartData, categoryPanelState } from '../src/services/categoryPresentation.ts'

test('category panels distinguish loading, unavailable, and API failure', () => {
  assert.equal(categoryPanelState(undefined, undefined), 'loading')
  assert.equal(categoryPanelState([], undefined), 'empty')
  assert.equal(categoryPanelState(undefined, new Error('HTTP 503')), 'error')
  assert.equal(categoryPanelState([{ category_code: '12', current: { monthly_inflation: null } }], undefined), 'ready')
})

test('historical plot aligns periods, preserves gaps and retains actual zero', () => {
  const history = ['2026-09', '2026-10', '2026-11'].map((current_period) => ({ current_period }))
  const category = { category_code: '01', historical_series: [
    { current_period: '2026-09', monthly_inflation: -1 },
    { current_period: '2026-11', monthly_inflation: 0 },
  ] }
  assert.deepEqual(categoryChartData(history, [category], 'monthly_inflation'), [
    { month: '2026-09', '01': -1 }, { month: '2026-10', '01': null }, { month: '2026-11', '01': 0 },
  ])
})


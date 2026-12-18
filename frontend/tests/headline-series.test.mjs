import test from 'node:test'
import assert from 'node:assert/strict'
import { headlineChartData, selectResearchSeries } from '../src/services/headlineChart.ts'
import { previewChartStart } from '../src/services/previewPeriods.ts'

const row = (period, status, level, reason = null) => ({
  period, status, level, reason, base_period: '2026-10',
  coverage_pct: null, observation_cutoff: null, observed_through: null,
})

test('base and closed line retain their levels and the provisional segment starts at the preceding close', () => {
  const base = row('2026-10', 'accepted_closed', 100)
  const close = row('2026-11', 'accepted_closed', 101)
  const early = row('2026-12', 'provisional', 103)
  const result = headlineChartData([base, close, early])
  assert.deepEqual(result.map((point) => [point.closed, point.provisional]), [[100, null], [101, 101], [null, 103]])
  assert.equal(result[2].base_period, '2026-10')
  assert.equal(headlineChartData([early])[0].provisional, 103)
})

test('gaps never seed a dashed connector and reasons and null levels are retained', () => {
  const close = row('2026-10', 'accepted_closed', 100)
  const gap = row('2026-11', 'unavailable', null, 'missing_link')
  const early = row('2026-12', 'provisional', 103)
  assert.deepEqual(headlineChartData([close, gap, early]).map((point) => [point.closed, point.provisional]),
    [[100, null], [null, null], [null, 103]])
  assert.equal(headlineChartData([gap])[0].reason, 'missing_link')
  assert.equal(headlineChartData([close, early])[0].provisional, null)
})

test('recovery-dependent months stay in the dashed series', () => {
  const recovery = { schema_name: 's201', failed_run_id: '28', recovery_run_id: '29' }
  const chart = headlineChartData([
    row('2026-10', 'accepted_closed', 100),
    { ...row('2026-11', 'provisional', 101), recovery_dependencies: [recovery] },
    { ...row('2026-12', 'provisional', 102), recovery_dependencies: [recovery] },
  ])
  assert.deepEqual(chart.map(({ closed, provisional }) => [closed, provisional]), [[100, 100], [null, 101], [null, 102]])
  assert.deepEqual(chart[2].recovery_dependencies, [recovery])
})

test('the requested chart start reflects the shared dashboard period filter', () => {
  assert.deepEqual(['3M', '6M', '1Y', '2Y', '3Y'].map((preset) => previewChartStart('2026-12', preset)),
    ['2026-10', '2026-07', '2026-01', '2025-01', '2024-01'])
})

test('method switching never fills a missing Jevons point with RMS', () => {
  const months = [
    { primary: row('2026-10', 'accepted_closed', 100), alternative: row('2026-10', 'accepted_closed', 100) },
    { primary: row('2026-11', 'unavailable', null), alternative: row('2026-11', 'accepted_closed', 101) },
  ]
  assert.deepEqual(headlineChartData(selectResearchSeries(months, 'primary')).map((point) => point.closed), [100, null])
  assert.deepEqual(headlineChartData(selectResearchSeries(months, 'alternative')).map((point) => point.closed), [100, 101])
})

import test from 'node:test'
import assert from 'node:assert/strict'
import { periodReason, previewChartStart, previewPeriodMonths } from '../src/services/previewPeriods.ts'

test('period controls use their exact calendar length without clamping to available history', () => {
  const end = '2026-12'
  const presets = ['3M', '6M', '1Y', '2Y', '3Y']
  assert.deepEqual(presets.map(previewPeriodMonths), [3, 6, 12, 24, 36])
  assert.deepEqual(presets.map((preset) => previewChartStart(end, preset)),
    ['2026-10', '2026-07', '2026-01', '2025-01', '2024-01'])
  assert.equal(previewChartStart('2027-01', '3M'), '2026-11')
  assert.match(periodReason.missing_months, /yeterli kesintisiz aylık geçmiş/)
  assert.match(periodReason.no_validated_index, /doğrulanmış bir endeks/)
})

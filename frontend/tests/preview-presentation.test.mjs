import test from 'node:test'
import assert from 'node:assert/strict'
import { previewMonths, previewStatus } from '../src/services/previewPresentation.ts'

test('latest partial month is visible and zero is distinct from missing', () => {
  const november = { current: '2026-11', previous: '2026-10', status: 'provisional', monthly_pct: 0 }
  const december = { current: '2026-12', previous: '2026-11', status: 'partial_window', monthly_pct: 0.8 }
  const january = { current: '2027-01', previous: '2026-12', status: 'unavailable', monthly_pct: null }
  const result = previewMonths([november, december, january])
  assert.equal(result.current, december)
  assert.equal(result.previous?.monthly_pct, 0)
  assert.equal(previewMonths([november, december], '2026-11').previous, undefined)
  assert.match(previewStatus(result.current.status), /Ay içi/)
  assert.match(previewStatus(result.previous.status), /Tamamlanan ay/)
})

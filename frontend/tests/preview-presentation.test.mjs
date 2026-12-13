import test from 'node:test'
import assert from 'node:assert/strict'
import { headlineLevelLabel, headlineLevelReason, previewMonths, previewStatus } from '../src/services/previewPresentation.ts'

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

test('a provisional index level is labelled ineligible as the next base', () => {
  assert.match(headlineLevelLabel('provisional'), /sonraki aya baz oluşturmaz/)
  assert.match(headlineLevelLabel('accepted_closed'), /kapanış/)
  assert.match(headlineLevelReason('policy_not_approved'), /henüz onaylanmadı/)
  assert.match(headlineLevelReason('missing_previous_level'), /kapanış seviyesi bulunmuyor/)
})

test('latest measured month stays visible outside the selected chart and empty charts stay empty', () => {
  const november = { current: '2026-11', previous: '2026-10', status: 'provisional', monthly_pct: 0 }
  const gap = { current: '2027-02', previous: '2027-01', status: 'unavailable', monthly_pct: null }
  const result = previewMonths([gap], undefined, november)
  assert.equal(result.current, undefined)
  assert.equal(result.latest?.monthly_pct, 0)
  assert.deepEqual(result.available, [])
  assert.equal(previewMonths([]).latest, undefined)
})

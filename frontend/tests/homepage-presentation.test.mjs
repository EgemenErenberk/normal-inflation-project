import test from 'node:test'
import assert from 'node:assert/strict'
import { latestJevons, matchesHomepageRevision, publicationLabel } from '../src/services/homepagePresentation.ts'

const point = (period, monthly_pct, extra = {}) => ({
  period, monthly_pct, method: 'jevons', role: 'primary', observation_status: 'open',
  status: 'provisional', revision_digest: 'revision', ...extra,
})

test('hero selects the latest published Jevons result, including measured zero', () => {
  const closed = point('2026-11', 0.2)
  const zero = point('2026-12', 0)
  const missing = point('2027-01', null)
  const rms = point('2027-02', 9, { role: 'alternative', method: 'root_mean_square' })
  assert.equal(latestJevons([rms, missing, zero, closed]), zero)
  assert.equal(latestJevons([missing, rms]), undefined)
})

test('category and contribution rows must match both month and publication revision', () => {
  const selected = point('2026-12', 1)
  assert.equal(matchesHomepageRevision({ period: '2026-12', revision_digest: 'revision' }, selected), true)
  assert.equal(matchesHomepageRevision({ period: '2026-11', revision_digest: 'revision' }, selected), false)
  assert.equal(matchesHomepageRevision({ period: '2026-12', revision_digest: 'older' }, selected), false)
  assert.equal(matchesHomepageRevision({ period: '2026-12', revision_digest: null },
    { ...selected, revision_digest: null }), false)
})

test('only an accepted result with a closed observation window is labelled closed', () => {
  const open = point('2026-12', 1)
  assert.equal(publicationLabel(open), 'Geçici sonuç')
  assert.equal(publicationLabel({ ...open, observation_status: 'closed' }), 'Geçici sonuç')
  assert.equal(publicationLabel({ ...open, observation_status: 'closed', status: 'accepted_closed' }), 'Kapanmış dönem')
  assert.equal(publicationLabel({ ...open, observation_status: 'unknown', status: 'unavailable' }), 'Kapanış durumu doğrulanmadı')
})

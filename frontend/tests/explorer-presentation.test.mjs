import test from 'node:test'
import assert from 'node:assert/strict'
import {
  coicopCode, explorerCsv, explorerUrl, matchesRevision, publicationLabel, visibleExplorerRows,
} from '../src/services/explorerPresentation.ts'

const row = (code, monthly, values = {}) => ({
  code, period: '2026-12', name_tr: code, revision_digest: 'current', revision: 2,
  level: code.length, monthly_inflation_pct: monthly, contribution_pp: null, coverage_pct: null,
  official_weight_pct: null, allocated_basket_weight_pct: null, covered_weight_pct: null,
  normalized_contribution_weight_pct: null, observation_cutoff: '2026-12-11',
  publication_status: 'partial_window', provisional: true, availability: monthly === null ? 'unavailable' : 'available',
  rate_basis: null, ...values,
})

test('URLs preserve a selected period, Turkish search and the reference hierarchy depth', () => {
  for (const code of ['01', '011', '0111', '01113', '0111311']) assert.ok(coicopCode.test(code))
  assert.equal(coicopCode.test('011131'), false)
  assert.equal(explorerUrl('0111311', '2026-11', 'tam yağlı süt'),
    '/kesfet/0111311?ay=2026-11&q=tam+ya%C4%9Fl%C4%B1+s%C3%BCt')
})

test('numeric sorting retains measured zero and puts missing values last', () => {
  const rows = [row('01', null), row('02', -2), row('03', 0), row('04', 1)]
  assert.deepEqual(visibleExplorerRows(rows, 'monthly_inflation_pct', 'all').map((r) => r.code), ['04', '03', '02', '01'])
  assert.deepEqual(visibleExplorerRows(rows, 'monthly_inflation_pct', 'available').map((r) => r.code), ['04', '03', '02'])
  assert.deepEqual(visibleExplorerRows(rows, 'source', 'unavailable').map((r) => r.code), ['01'])
})

test('a rendered result set must use the same period and revision', () => {
  assert.equal(matchesRevision([row('01', 0)], '2026-12', 'current'), true)
  assert.equal(matchesRevision([row('01', 0)], '2026-11', 'current'), false)
  assert.equal(matchesRevision([row('01', 0, { revision_digest: 'old' })], '2026-12', 'current'), false)
  assert.equal(matchesRevision([row('01', null, { revision_digest: null })], '2026-12', null), true)
  assert.equal(publicationLabel(row('01', 0)), 'Geçici · ay içi')
  assert.equal(publicationLabel(row('01', null, { provisional: null })), 'Yayın yok')
})

test('CSV protects text, preserves source precision and leaves missing fields blank', () => {
  const rows = [row('0111311', 0, { name_tr: '  =1+2;"kalem"', contribution_pp: -0.0012345678901234567 })]
  const csv = explorerCsv(rows, '@arama', true)
  assert.ok(csv.startsWith('\uFEFF'))
  assert.ok(csv.includes('"\'@arama";"2026-12";"0111311";"\'  =1+2;""kalem""";7;0;-0,0012345678901234567;;;;;'))
  assert.ok(csv.includes('"Son erişilebilir geçmiş"'))
  assert.ok(csv.endsWith('\r\n'))
  for (const dangerous of ['+1', '-1', '@a', '\t=1', '\rfoo', '\nfoo', '\u0000 =1']) {
    assert.ok(explorerCsv([row('01', 0, { name_tr: dangerous })], 'arama', false).includes('"\'' + dangerous + '"'))
  }
})

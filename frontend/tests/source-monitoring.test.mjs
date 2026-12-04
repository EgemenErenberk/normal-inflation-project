import assert from 'node:assert/strict'
import test from 'node:test'
import { filterSources, groupSources, sortSources, sourceSummary } from '../src/services/sourceMonitoring.ts'

const categories = [{ code: '06', name: 'Sağlık' }, { code: '01', name: 'Gıda' }, { code: '02', name: 'Tütün' }]
const sources = [
  { id: 'a', categoryCode: '01', sourceName: 'Şube 2', retailerId: 'r', retailers: ['Çağrı'], status: 'active',
    recordCount: 100, lastSuccess: '2026-12-04T09:30:00+03:00', coverage: 98.5 },
  { id: 'b', categoryCode: '01', sourceName: 'Şube 10', retailerId: 'r', retailers: ['Çağrı'], status: 'delayed',
    recordCount: 200, lastSuccess: '2026-11-01T09:30:00+03:00', coverage: 91 },
  { id: 'c', categoryCode: '06', sourceName: 'Hastane', retailers: ['Bir Kurum'], status: 'unknown',
    recordCount: null, lastSuccess: null, coverage: null },
  { id: 'd', categoryCode: '06', sourceName: 'Tıp Merkezi', retailers: [], status: 'error',
    recordCount: 0, lastSuccess: null, coverage: 0 },
]

test('official category order, empty categories and distinct source and retailer counts', () => {
  const { groups, sources: unique } = groupSources(categories, [...sources, sources[0]])
  assert.deepEqual(groups.map((group) => [group.code, group.sources.length]), [['01', 2], ['02', 0], ['06', 2]])
  assert.deepEqual(sourceSummary(unique), {
    total: 4, records: 300, missingCounts: 1, retailers: 1, latest: '2026-12-04T09:30:00+03:00',
    active: 1, delayed: 1, inactive: 1, unknown: 1,
  })
  assert.equal(sourceSummary([sources[2]]).records, null)
})

test('Turkish search by category, provider, source and status', () => {
  const [health, food] = categories
  assert.deepEqual(filterSources(sources.slice(0, 2), food, 'gida cagri', 'delayed').map((s) => s.id), ['b'])
  assert.deepEqual(filterSources(sources.slice(0, 2), food, '01 sube 2', 'all').map((s) => s.id), ['a'])
  assert.deepEqual(filterSources(sources.slice(2), health, 'bir kurum', 'unknown').map((s) => s.id), ['c'])
  assert.deepEqual(filterSources(sources.slice(2), health, '', 'inactive').map((s) => s.id), ['d'])
  assert.equal(filterSources(sources.slice(0, 2), food, 'giyim', 'all').length, 0)
})

test('sorts names and measurements without placing missing values before observed values', () => {
  assert.deepEqual(sortSources(sources.slice(0, 2), 'name', 'asc').map((s) => s.id), ['a', 'b'])
  assert.deepEqual(sortSources(sources, 'recordCount', 'desc').map((s) => s.id), ['b', 'a', 'd', 'c'])
  assert.deepEqual(sortSources(sources, 'coverage', 'asc').map((s) => s.id), ['d', 'b', 'a', 'c'])
  assert.deepEqual(sortSources(sources, 'lastSuccess', 'desc').map((s) => s.id), ['a', 'b', 'c', 'd'])
})


import type { ExplorerMetrics, ExplorerNode } from './explorerApi'

export const publicationMonth = /^\d{4}-(0[1-9]|1[0-2])$/
export const coicopCode = /^(?:\d{2}|\d{3}|\d{4}|\d{5}|\d{7})$/

export function explorerUrl(code?: string, period?: string, query?: string) {
  const params = new URLSearchParams()
  if (period) params.set('ay', period)
  if (query) params.set('q', query)
  const search = params.toString()
  return `/kesfet${code ? '/' + encodeURIComponent(code) : ''}${search ? '?' + search : ''}`
}

export function matchesRevision(rows: readonly ExplorerMetrics[], period: string, digest: string | null) {
  return rows.every((row) => row.period === period && row.revision_digest === digest)
}

export function publicationLabel(row: Pick<ExplorerMetrics, 'provisional' | 'publication_status'>) {
  if (row.provisional === null) return 'Yayın yok'
  if (!row.provisional) return 'Kapanmış dönem'
  return row.publication_status === 'partial_window' ? 'Geçici · ay içi' : 'Geçici sonuç'
}

export const contributionReasons: Record<string, string> = {
  missing_publication: 'Bu ay için yayımlanmış karşılaştırma yok.',
  missing_jevons_evidence: 'Genel Jevons sepetiyle eşleşen katkı kanıtı bulunmuyor.',
  jevons_reconciliation_failed: 'Katkı, yayımlanan Jevons sepetiyle uzlaştırılamadı.',
  no_comparable_items: 'Genel sepette bu başlık için karşılaştırılabilir kalem yok.',
}

const collator = new Intl.Collator('tr-TR', { sensitivity: 'base', numeric: true })
export type ExplorerSort = 'source' | 'name' | 'monthly_inflation_pct' | 'contribution_pp' | 'coverage_pct'
export type AvailabilityFilter = 'all' | 'available' | 'unavailable'

export function visibleExplorerRows(rows: readonly ExplorerNode[], sort: ExplorerSort, availability: AvailabilityFilter) {
  const filtered = rows.filter((row) => availability === 'all' || row.availability === availability)
  if (sort === 'source') return filtered
  const byName = (left: ExplorerNode, right: ExplorerNode) =>
    collator.compare(left.name_tr, right.name_tr) || left.code.localeCompare(right.code)
  return filtered.sort((left, right) => {
    if (sort === 'name') return byName(left, right)
    const a = left[sort], b = right[sort]
    if (a === null) return b === null ? byName(left, right) : 1
    if (b === null) return -1
    return b - a || byName(left, right)
  })
}

function csvText(value: string) {
  const safe = /^[\s\x00-\x1f\x7f]*[=+\-@]|^[\t\r\n]/u.test(value) ? "'" + value : value
  return '"' + safe.replace(/"/g, '""') + '"'
}

export function explorerCsv(rows: readonly ExplorerNode[], scope: string, stale: boolean) {
  const headings = [
    'Sonuç kapsamı', 'Dönem', 'COICOP', 'Ad', 'Düzey', 'Aylık değişim (%)', 'Katkı (yüzde puan)', 'Kapsam (%)',
    'Resmî ağırlık (%)', 'Dağıtılmış ağırlık (%)', 'Kapsanan ağırlık (%)', 'Normalize katkı ağırlığı (%)',
    'Yayın durumu', 'Veri kesimi', 'Revizyon', 'Geçmiş verisi', 'Oran dayanağı',
  ]
  const records = rows.map((row) => [
    scope, row.period, row.code, row.name_tr, row.level, row.monthly_inflation_pct, row.contribution_pp, row.coverage_pct,
    row.official_weight_pct, row.allocated_basket_weight_pct, row.covered_weight_pct, row.normalized_contribution_weight_pct,
    publicationLabel(row), row.observation_cutoff, row.revision, stale ? 'Son erişilebilir geçmiş' : '',
    row.rate_basis === 'headline_basket' ? 'Genel Jevons sepeti'
      : row.rate_basis === 'published_category_items' ? 'Kategori sepeti' : '',
  ])
  return '\uFEFF' + [headings, ...records].map((record) => record.map((value) =>
    value === null ? '' : typeof value === 'number' ? String(value).replace('.', ',') : csvText(value),
  ).join(';')).join('\r\n') + '\r\n'
}

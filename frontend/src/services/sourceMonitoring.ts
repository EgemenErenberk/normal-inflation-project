import type { DataSource } from '@/types'

export interface SourceCategory {
  code: string
  name: string
}

export type SourceFilter = 'all' | 'active' | 'delayed' | 'inactive' | 'unknown'
export type SourceSortKey = 'name' | 'recordCount' | 'lastSuccess' | 'coverage' | 'status'

export const STATUS_LABEL = {
  active: 'Aktif', delayed: 'Gecikmeli', paused: 'Pasif', error: 'Başarısız', unknown: 'Bilinmiyor',
} as const

const collator = new Intl.Collator('tr-TR', { sensitivity: 'base', numeric: true })

export function sourceName(source: DataSource) {
  return source.sourceName ?? source.name
}

export function groupSources(categories: SourceCategory[], sources: DataSource[]) {
  const uniqueSources = new Map<string, DataSource>()
  for (const source of sources) if (!uniqueSources.has(source.id)) uniqueSources.set(source.id, source)
  const groups = new Map(categories.map((category) => [category.code, [] as DataSource[]]))
  const unclassified: DataSource[] = []
  for (const source of uniqueSources.values()) {
    const rows = source.categoryCode ? groups.get(source.categoryCode) : undefined
    const destination = rows ?? unclassified
    destination.push(source)
  }
  return {
    sources: [...uniqueSources.values()],
    groups: [...categories].sort((a, b) => collator.compare(a.code, b.code)).map((category) => ({
      ...category, sources: groups.get(category.code) ?? [],
    })),
    unclassified,
  }
}

export function sourceSummary(sources: DataSource[]) {
  let recordCount = 0
  let knownCounts = 0
  let latest: string | null = null
  const counts = { active: 0, delayed: 0, inactive: 0, unknown: 0 }
  const retailers = new Set<string>()
  for (const source of sources) {
    if (source.recordCount != null) {
      recordCount += source.recordCount
      knownCounts++
    }
    if (source.retailerId) retailers.add(source.retailerId)
    if (source.lastSuccess && Number.isFinite(Date.parse(source.lastSuccess)) &&
        (!latest || Date.parse(source.lastSuccess) > Date.parse(latest))) latest = source.lastSuccess
    const status = source.status === 'paused' || source.status === 'error' ? 'inactive' : source.status
    counts[status]++
  }
  return { total: sources.length, records: knownCounts ? recordCount : null, missingCounts: sources.length - knownCounts,
    retailers: retailers.size, latest, ...counts }
}

function normalized(value: string) {
  return value.toLocaleLowerCase('tr-TR').normalize('NFD').replace(/\p{M}/gu, '').replace(/ı/g, 'i')
}

export function filterSources(sources: DataSource[], category: SourceCategory, query: string, status: SourceFilter) {
  const cleaned = normalized(query).trim()
  if (/^(0[1-9]|1[0-3])$/.test(cleaned) && cleaned !== category.code) return []
  const terms = cleaned.split(/\s+/).filter(Boolean)
  return sources.filter((source) => {
    if (status === 'inactive' ? source.status !== 'paused' && source.status !== 'error'
      : status !== 'all' && source.status !== status) return false
    const text = normalized([category.code, category.name, sourceName(source), ...source.retailers].join(' '))
    return terms.every((term) => text.includes(term))
  })
}

export function sortSources(sources: DataSource[], key: SourceSortKey, direction: 'asc' | 'desc') {
  const value = (source: DataSource) => {
    if (key === 'name') return sourceName(source)
    if (key === 'status') return STATUS_LABEL[source.status]
    if (key === 'lastSuccess') {
      const time = source.lastSuccess ? Date.parse(source.lastSuccess) : NaN
      return Number.isFinite(time) ? time : null
    }
    return source[key]
  }
  return [...sources].sort((a, b) => {
    const left = value(a)
    const right = value(b)
    if (left == null) return right == null ? 0 : 1
    if (right == null) return -1
    const order = typeof left === 'number' && typeof right === 'number'
      ? left - right : collator.compare(String(left), String(right))
    return direction === 'asc' ? order : -order
  })
}


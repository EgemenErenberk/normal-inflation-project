import type { PreliminaryComparison } from './preliminaryInflation'

export function previewMonths(rows: PreliminaryComparison[], selected?: string, historyLatest?: PreliminaryComparison | null) {
  const available = rows.filter((row) => row.status !== 'unavailable')
    .sort((a, b) => b.current.localeCompare(a.current))
  const windowLatest = available.find((row) => row.monthly_pct != null) ?? available[0]
  const latest = historyLatest ?? windowLatest
  const current = available.find((row) => row.current === selected) ?? windowLatest
  return { available, latest, current, previous: available.find((row) => row.current === current?.previous) }
}

export function previewStatus(status: PreliminaryComparison['status']) {
  if (status === 'partial_window') return 'Ay içi · geçici sonuç'
  if (status === 'provisional') return 'Tamamlanan ay · geçici sonuç'
  return 'Karşılaştırılabilir sonuç yok'
}

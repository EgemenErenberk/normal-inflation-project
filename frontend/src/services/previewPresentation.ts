import type { PreliminaryComparison } from './preliminaryInflation'

export function previewMonths(rows: PreliminaryComparison[], selected?: string) {
  const available = rows.filter((row) => row.status !== 'unavailable')
    .sort((a, b) => b.current.localeCompare(a.current))
  const current = available.find((row) => row.current === selected) ?? available[0]
  return { available, current, previous: available.find((row) => row.current === current?.previous) }
}

export function previewStatus(status: PreliminaryComparison['status']) {
  if (status === 'partial_window') return 'Ay içi · geçici sonuç'
  if (status === 'provisional') return 'Tamamlanan ay · geçici sonuç'
  return 'Karşılaştırılabilir sonuç yok'
}

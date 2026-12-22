import type { ExplorerNode } from './explorerApi'

export type DivisionMetric = 'monthly_inflation_pct' | 'contribution_pp' | 'coverage_pct'

export function divisionComparison(rows: readonly ExplorerNode[], metric: DivisionMetric) {
  const extent = Math.max(0, ...rows.map((row) => Math.abs(row[metric] ?? 0)))
  const order = [...rows].sort((left, right) => {
    const a = left[metric], b = right[metric]
    if (a === null) return b === null ? left.code.localeCompare(right.code) : 1
    if (b === null) return -1
    return b - a || left.code.localeCompare(right.code)
  })
  return order.map((row) => {
    const value = row[metric]
    return { row, value, width: value === null || extent === 0 ? 0 : 50 * Math.abs(value) / extent }
  })
}

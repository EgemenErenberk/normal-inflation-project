import type { CategoryPeriod, CategorySummary } from './categoryInflation'

export type HistoricalMetric = 'monthly_inflation' | 'price_index' | 'common_coverage'

export function categoryChartData(history: CategoryPeriod[], categories: CategorySummary[], metric: HistoricalMetric) {
  const series = categories.map((category) => ({
    code: category.category_code,
    periods: new Map(category.historical_series.map((row) => [row.current_period, row[metric]])),
  }))
  return history.map(({ current_period: month }) => ({
    month,
    ...Object.fromEntries(series.map(({ code, periods }) => [code, periods.get(month) ?? null])),
  }))
}

export function categoryPanelState(categories: CategorySummary[] | undefined, error: unknown) {
  if (error) return 'error'
  if (!categories) return 'loading'
  return categories.length ? 'ready' : 'empty'
}


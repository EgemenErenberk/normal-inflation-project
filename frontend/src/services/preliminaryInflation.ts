import type { DateRange } from '@/types'
import { apiGet } from './apiClient'

export interface PreliminaryComparison {
  previous: string
  current: string
  status: 'provisional' | 'partial_window' | 'no_comparable_items' | 'unavailable'
  monthly_pct: number | null
  method: 'root_mean_square' | null
  common_coverage_pct: number | null
  common_items: number | null
  tracked_product_series: number | null
  excluded_items: number | null
  observed_through: string | null
  engine_month_complete: boolean | null
  source_failures: Record<string, string>
  missing_groups: { code: string; missing_weight_pct: number }[]
  source_audit: {
    calendar_verified: boolean
    sources_at_month_end: number
    early_daily_sources: number
    uncertain_sources: number
  } | null
}

export const getPreliminaryInflation = (range: DateRange) =>
  apiGet<PreliminaryComparison[]>('/inflation/preliminary', { start: range.start, end: range.end })

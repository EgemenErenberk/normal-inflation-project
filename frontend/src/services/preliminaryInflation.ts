import type { DateRange } from '@/types'
import { apiGet, apiGetPublication } from './apiClient'
import { env } from '@/config/env'

export type ResearchMethod = 'jevons' | 'root_mean_square'

export interface ResearchWeights {
  year: number
  identity: string
  status: 'annual_weights' | 'previous_year_preview'
}

export interface ProvisionalIngestionRecovery {
    schema_name: string
    failed_run_id: string
    recovery_run_id: string
    provenance: 'subsequent_completed_success'
    coverage_verified: false
    catalog_completed: false
}

export interface PreliminaryComparison {
  provisional_ingestion_recoveries?: ProvisionalIngestionRecovery[] | null
  research_weights?: ResearchWeights | null
  previous: string
  current: string
  status: 'provisional' | 'partial_window' | 'no_comparable_items' | 'unavailable'
  monthly_pct: number | null
  jevons?: { monthly_pct: number | null; unavailable_reason: string | null } | null
  method: 'root_mean_square' | null
  common_coverage_pct: number | null
  common_items: number | null
  tracked_product_series: number | null
  excluded_items: number | null
  observed_through: string | null
  observation_cutoff?: string | null
  calculated_at?: string | null
  exclusion_reasons?: Record<string, number>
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

export const getPreliminaryInflation = (range: DateRange, onHeaders?: (headers: Headers) => void) =>
  apiGet<PreliminaryComparison[]>(env.preliminaryDashboard ? '/preview/comparisons' : '/inflation/preliminary',
    { start: range.start, end: range.end }, onHeaders)

export const getPreliminaryMeta = () => apiGet<{
  reference_period: string
  observation_start: string
  observation_cutoff: string
  calculated_at: string
} | null>('/preview/meta')

export const getPreviewHistoryMeta = () => apiGet<{
  first: string | null
  last: string | null
  available_months: string[]
  latest_monthly: PreliminaryComparison | null
  history_status: 'current' | 'stale'
} | null>('/preview/history/meta')

export const getPreviewPeriod = (end: string, months: number, series = 'headline', method?: ResearchMethod,
                                  onHeaders?: (headers: Headers) => void) => apiGet<{
  start: string
  end: string
  months: number
  monthly_or_cumulative_pct: number | null
  status: 'complete' | 'provisional' | 'partial_window' | 'unavailable'
  reason: string | null
  missing_months: string[]
  incomplete_window: boolean
}>('/preview/history/period', { end, months, series, method }, onHeaders)

export interface HeadlineSeriesPoint {
  recovery_dependencies?: ProvisionalIngestionRecovery[]
  period: string
  base_period: string | null
  level: number | null
  status: 'accepted_closed' | 'provisional' | 'unavailable'
  reason: string | null
  coverage_pct: number | null
  observed_through: string | null
  observation_cutoff: string | null
}

export interface ResearchIndicator extends HeadlineSeriesPoint {
  method: ResearchMethod
  role: 'primary' | 'alternative'
  monthly_pct: number | null
  previous_period: string
  common_items: number | null
  effective_weight_pct?: number | null
  revision_digest: string | null
  research_weights?: ResearchWeights | null
  provisional_ingestion_recoveries?: ProvisionalIngestionRecovery[] | null
  observation_status: 'closed' | 'open' | 'unknown'
}

export interface ResearchMonth {
  period: string
  primary: ResearchIndicator
  alternative: ResearchIndicator
}

export const getResearchSeries = ({ start, end }: Pick<DateRange, 'start' | 'end'>) =>
  apiGetPublication<ResearchMonth[]>('/preview/history/research-series', { start, end })

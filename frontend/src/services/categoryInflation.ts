import type { DateRange } from '@/types'
import { apiGet } from './apiClient'
import { env } from '@/config/env'

export interface CategoryPeriod {
  previous_period: string
  current_period: string
  monthly_inflation: number | null
  annual_inflation: number | null
  cumulative_inflation: number | null
  price_index: number | null
  previous_period_coverage: number | null
  current_period_coverage: number | null
  common_coverage: number | null
  observed_product_count: number | null
  comparable_product_count: number | null
  comparable_item_count: number | null
  excluded_item_count: number | null
  excluded_weight: number | null
  calculation_status: 'complete' | 'preliminary' | 'partial_coverage' | 'insufficient_data' | 'unavailable'
  last_observation_date: string | null
  last_calculated_at: string | null
  previous_observations: { start: string | null; end: string | null } | null
  current_observations: { start: string | null; end: string | null } | null
  contribution_pp: number | null
  contribution_method: string | null
  source_failures: string[]
}

export interface CategorySummary {
  category_code: string
  category_name: string
  category_weight: number
  base_period: string
  current: CategoryPeriod
  historical_series: CategoryPeriod[]
}

interface CategoryItem {
  code: string
  name: string
  weight: number
  monthly: number | null
  reason: string | null
}

export interface CategoryDetail extends CategorySummary {
  current: CategoryPeriod & {
    items: CategoryItem[]
    subcategories: (Pick<CategoryItem, 'code' | 'weight' | 'monthly'> & { name: string | null })[]
  }
}

const params = ({ start, end }: DateRange, month?: string) => ({ start, end, month })
const categoryPath = () => env.preliminaryDashboard ? '/preview/categories' : '/inflation/categories'

export const getCategorySummaries = (range: DateRange, month?: string, onHeaders?: (headers: Headers) => void) =>
  apiGet<CategorySummary[]>(categoryPath(), params(range, month), onHeaders)

export const getCategoryDetail = (code: string, range: DateRange, month?: string, onHeaders?: (headers: Headers) => void) =>
  apiGet<CategoryDetail>(categoryPath() + '/' + code, params(range, month), onHeaders)


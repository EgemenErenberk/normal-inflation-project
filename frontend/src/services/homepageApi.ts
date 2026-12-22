import { apiGetPublication } from './apiClient'

export interface HomepageCoicopRow {
  code: string
  name_tr: string
  period: string
  revision_digest: string | null
  monthly_inflation_pct: number | null
  rate_basis: 'headline_basket' | 'published_category_items' | null
  contribution_pp: number | null
}

export const getHomepageCategories = (period: string) =>
  apiGetPublication<HomepageCoicopRow[]>('/preview/coicop', { period })

export const getHomepageContributions = (period: string) =>
  apiGetPublication<{
    period: string
    positive: HomepageCoicopRow[]
    negative: HomepageCoicopRow[]
    contribution_unavailable_reason: string | null
  }>('/preview/coicop/contributions', { period, level: 7, limit: 3 })

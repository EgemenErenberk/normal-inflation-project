import { apiGet } from './apiClient'
import type { ProvisionalIngestionRecovery } from './preliminaryInflation'

export type CoicopLevel = 2 | 3 | 4 | 5 | 7

export interface ExplorerMetrics {
  period: string
  revision: number | null
  revision_digest: string | null
  monthly_inflation_pct: number | null
  rate_basis: 'headline_basket' | 'published_category_items' | null
  contribution_pp: number | null
  contribution_unavailable_reason: string | null
  coverage_pct: number | null
  official_weight_pct: number | null
  allocated_basket_weight_pct: number | null
  covered_weight_pct: number | null
  normalized_contribution_weight_pct: number | null
  weight_source: string | null
  weight_year: number | null
  weight_status: 'annual_weights' | 'previous_year_preview' | null
  observation_cutoff: string | null
  provisional: boolean | null
  availability: 'available' | 'unavailable'
  publication_status: 'provisional' | 'partial_window' | 'no_comparable_items' | 'unavailable' | null
  provisional_ingestion_recoveries: ProvisionalIngestionRecovery[]
}

export interface ExplorerNode extends ExplorerMetrics {
  code: string
  parent_code: string | null
  name_tr: string
  name_en: string
  level: CoicopLevel
  breadcrumbs: { code: string; name_tr: string; name_en: string }[]
  has_children: boolean
}

export interface ExplorerRevision {
  period: string
  revision: RevisionMetadata
  superseded: RevisionMetadata[]
}

interface RevisionMetadata {
  digest: string
  number: number
  headline_closed: boolean | null
  accepted_at: string
  provenance: {
    observation_cutoff: string
    calculated_at: string
    reference_period: string
    weight_version: string | null
    weight_year: number | null
    archive_guarantee: 'full_reconciliation' | 'metadata_change_aware_preview'
  }
}

export const SEARCH_LIMIT = 30
const RANKING_LIMIT = 5

async function read<T>(suffix: string, query: Record<string, string | number>) {
  let stale = false
  const data = await apiGet<T>(suffix, query, (headers) => {
    stale = headers.get('X-Inflation-History-Status') === 'stale'
  })
  return { data, stale }
}

const coicop = '/preview/coicop'

export const explorerApi = {
  revision: (period: string) => read<ExplorerRevision[]>('/preview/history/revisions', { start: period, end: period }),
  roots: (period: string) => read<ExplorerNode[]>(coicop, { period }),
  node: (period: string, code: string) =>
    read<{ node: ExplorerNode; children: ExplorerNode[] }>(`${coicop}/${encodeURIComponent(code)}`, { period }),
  search: (period: string, q: string) => read<ExplorerNode[]>(`${coicop}/search`, { period, q, limit: SEARCH_LIMIT }),
  rankings: (period: string, level: CoicopLevel) =>
    read<{ period: string; positive: ExplorerNode[]; negative: ExplorerNode[]; contribution_unavailable_reason: string | null }>(
      `${coicop}/contributions`, { period, level, limit: RANKING_LIMIT },
    ),
  history: (code: string, start: string, end: string) =>
    read<ExplorerMetrics[]>(`${coicop}/${encodeURIComponent(code)}/history`, { start, end }),
}

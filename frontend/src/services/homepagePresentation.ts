import type { HomepageCoicopRow } from './homepageApi'
import type { ResearchIndicator } from './preliminaryInflation'

export function latestJevons(points: readonly ResearchIndicator[]) {
  return points.reduce<ResearchIndicator | undefined>((latest, point) =>
    point.method === 'jevons' && point.role === 'primary' && point.monthly_pct !== null
      && (!latest || point.period > latest.period) ? point : latest, undefined)
}

export function matchesHomepageRevision(row: HomepageCoicopRow, point: ResearchIndicator) {
  return !!point.revision_digest && row.period === point.period && row.revision_digest === point.revision_digest
}

export function publicationLabel(point: ResearchIndicator) {
  if (point.status === 'accepted_closed' && point.observation_status === 'closed') return 'Kapanmış dönem'
  if (point.observation_status === 'open' || point.status === 'provisional') return 'Geçici sonuç'
  return 'Kapanış durumu doğrulanmadı'
}

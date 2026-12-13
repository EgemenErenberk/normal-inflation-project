import useSWR from 'swr'
import { getHeadlineLevel } from '@/services/preliminaryInflation'
import { headlineLevelLabel, headlineLevelReason } from '@/services/previewPresentation'
import { formatDate, formatNumber, formatPercent, formatPeriod } from '@/lib/format'
import { Card } from '@/components/ui/Card'
import { ErrorState, Skeleton } from '@/components/ui/States'

export function HeadlineIndex({ month }: { month: string }) {
  const { data, error, mutate } = useSWR(['preview-headline-index', month], () => getHeadlineLevel(month))
  if (error) return <ErrorState error={error} onRetry={() => void mutate()} />
  if (!data) return <Skeleton className="h-20" />
  return <Card className="space-y-1 p-4">
    <h3 className="text-xs font-medium text-navy">Öncü araştırma endeksi</h3>
    <p className="num text-xl font-semibold text-navy">{formatNumber(data.level, 2)}</p>
    {data.level == null
      ? <p className="text-xs text-muted">{headlineLevelReason(data.reason)}</p>
      : <p className="text-xs text-muted">
        {headlineLevelLabel(data.status)}
        {data.base_period && <> · Baz {formatPeriod(data.base_period, 'long')} = 100</>}
        {data.coverage_pct != null && <> · Ortak kapsam {formatPercent(data.coverage_pct)}</>}
        {data.observation_cutoff && <> · Kesim {formatDate(data.observation_cutoff)}</>}
        {data.revision && <> · Revizyon {data.revision.number}</>}
      </p>}
  </Card>
}

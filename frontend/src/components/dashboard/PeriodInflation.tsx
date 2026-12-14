import useSWR from 'swr'
import type { DateRange } from '@/types'
import { formatPeriod, formatSignedPercent } from '@/lib/format'
import { getPreviewPeriod } from '@/services/preliminaryInflation'
import type { ResearchMethod } from '@/services/preliminaryInflation'
import { periodReason, previewPeriodMonths } from '@/services/previewPeriods'
import { Card } from '@/components/ui/Card'
import { ErrorState, Skeleton } from '@/components/ui/States'

export function PeriodInflation({ range, series = 'headline', method }: {
  range: DateRange; series?: string; method?: ResearchMethod
}) {
  const months = previewPeriodMonths(range.preset)
  const { data, error, mutate } = useSWR(['preview-period', range.end, months, series, method],
    () => getPreviewPeriod(range.end, months, series, method))
  if (error) return <ErrorState error={error} onRetry={() => void mutate()} />
  if (!data) return <Skeleton className="h-20" />
  const value = data.monthly_or_cumulative_pct
  return <Card className="space-y-1 p-4">
    <h3 className="text-xs font-medium text-navy">{months} aylık birikimli değişim</h3>
    <p className="num text-xl font-semibold text-navy">{value == null ? '—' : formatSignedPercent(value)}</p>
    <p className="text-xs text-muted">{value == null
      ? periodReason[data.reason ?? ''] ?? 'Birikimli sonuç bulunmuyor.'
      : `${formatPeriod(data.start)} – ${formatPeriod(data.end)} · ${data.status === 'complete' ? 'Tamamlanan dönem' : 'Geçici sonuç'}`}</p>
    {data.incomplete_window && data.reason !== 'partial_window' &&
      <p className="text-xs text-muted">Seçili aralık ay içi gözlemler içeriyor.</p>}
  </Card>
}

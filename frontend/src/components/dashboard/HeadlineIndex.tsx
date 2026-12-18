import type { HeadlineSeriesPoint } from '@/services/preliminaryInflation'
import { headlineLevelLabel, headlineLevelReason } from '@/services/previewPresentation'
import { formatDate, formatNumber, formatPercent, formatPeriod } from '@/lib/format'
import { Card } from '@/components/ui/Card'

export function HeadlineIndex({ month, data, methodLabel }: { month: string; data?: HeadlineSeriesPoint; methodLabel: string }) {
  return <Card className="space-y-1 p-4">
    <h3 className="text-xs font-medium text-navy">Araştırma endeksi · {methodLabel}</h3>
    <p className="text-xs text-muted">{formatPeriod(month, 'long')}</p>
    <p className="num text-xl font-semibold text-navy">{formatNumber(data?.level, 2)}</p>
    {data?.level == null
      ? <p className="text-xs text-muted">{headlineLevelReason(data?.reason ?? null)}</p>
      : <p className="text-xs text-muted">
        {headlineLevelLabel(data.status, !!data.recovery_dependencies?.length)}
        {data.base_period && <> · Baz {formatPeriod(data.base_period, 'long')} = 100</>}
        {data.coverage_pct != null && <> · Ortak kapsam {formatPercent(data.coverage_pct)}</>}
        {data.observation_cutoff && <> · Kesim {formatDate(data.observation_cutoff)}</>}
      </p>}
  </Card>
}

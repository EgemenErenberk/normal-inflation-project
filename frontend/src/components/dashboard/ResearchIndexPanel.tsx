import useSWR from 'swr'
import type { DateRange } from '@/types'
import { formatPeriod } from '@/lib/format'
import { getHeadlineSeries } from '@/services/preliminaryInflation'
import { headlineLevelReason } from '@/services/previewPresentation'
import { HeadlineSeriesChart } from '@/components/charts/HeadlineSeriesChart'
import { Card, CardHeader } from '@/components/ui/Card'
import { EmptyState, ErrorState, Skeleton } from '@/components/ui/States'
import { HeadlineIndex } from './HeadlineIndex'
import { PeriodInflation } from './PeriodInflation'

export function ResearchIndexPanel({ range, month = range.end }: { range: DateRange; month?: string }) {
  const { data, error, mutate } = useSWR(['headline-series', range.start, range.end], () => getHeadlineSeries(range))
  const selected = data?.find((point) => point.period === month)
  const base = data?.find((point) => point.base_period)?.base_period
  const visible = data?.some((point) => point.level !== null)
  const end = data?.[data.length - 1]
  return <section aria-label="Araştırma endeksi" className="space-y-3">
    <div className="grid gap-3 md:grid-cols-2">
      {error ? <Card><ErrorState error={error} onRetry={() => void mutate()} /></Card>
        : !data ? <Skeleton className="h-24" /> : <HeadlineIndex month={month} data={selected} />}
      <PeriodInflation range={range} />
    </div>
    <Card>
      <CardHeader title="Öncü araştırma endeksi gelişimi"
        description={base ? `Baz dönem ${formatPeriod(base, 'long')} = 100` : undefined} />
      {error ? <ErrorState error={error} onRetry={() => void mutate()} />
        : !data ? <div className="p-4"><Skeleton className="h-64" /></div>
        : !visible ? <EmptyState title="Seçilen aralıkta endeks seviyesi yok" description={headlineLevelReason(end?.reason ?? null)} />
        : <div className="space-y-2 px-3 pb-4 sm:px-5">
          <HeadlineSeriesChart points={data} />
          {data.some((point) => point.level === null) &&
            <p className="text-xs text-muted">Eksik veya doğrulanmamış dönemler grafikte boş bırakılır.</p>}
          {data.some((point) => point.status === 'provisional') &&
            <p className="text-xs text-muted">Kesikli bölüm geçicidir. Dönem tamamlandığında endeks seviyesi değişebilir.</p>}
        </div>}
    </Card>
  </section>
}

import { useState } from 'react'
import useSWR from 'swr'
import { useDateRange } from '@/context/DateRangeContext'
import { formatDate, formatDateTime, formatNumber, formatPercent, formatPeriod, formatSignedPercent } from '@/lib/format'
import { getPreliminaryInflation, getPreviewHistoryMeta } from '@/services/preliminaryInflation'
import { previewMonths, previewStatus } from '@/services/previewPresentation'
import type { DateRange } from '@/types'
import { InflationTrendChart } from '@/components/charts/InflationTrendChart'
import { Card, CardHeader } from '@/components/ui/Card'
import { ErrorState, Skeleton } from '@/components/ui/States'
import { PreliminaryCoverageDetails } from './CoverageDetails'
import { PeriodInflation } from './PeriodInflation'
import { HeadlineIndex } from './HeadlineIndex'

export function PreliminaryDashboard() {
  const { range, previewUnavailable } = useDateRange()
  if (previewUnavailable) return <Card className="p-5">Henüz doğrulanmış öncü hesaplama çıktısı yok.</Card>
  if (!range) return <Skeleton className="h-40" />
  return <PreviewComparisons key={`${range.start}:${range.end}`} range={range} />
}

function PreviewComparisons({ range }: { range: DateRange }) {
  const [month, setMonth] = useState<string>()
  const { data: history } = useSWR('preview-history-meta', getPreviewHistoryMeta)
  const { data, error, mutate } = useSWR(['preview-comparisons', range.start, range.end],
    () => getPreliminaryInflation(range))
  if (error) return <ErrorState error={error} onRetry={() => void mutate()} />
  if (!data) return <Skeleton className="h-40" />
  const { available, current, previous, latest } = previewMonths(data, month, history?.latest_monthly)
  const rate = (value: number | null | undefined) => value == null ? '—' : formatSignedPercent(value)
  if (!current) return <section className="flex flex-col gap-3">
    <Card className="p-5">
      <p>Seçilen aralıkta öncü aylık sonuç yok.</p>
      {latest && <p className="text-xs text-muted">
        Son öncü aylık değişim · {formatPeriod(latest.current, 'long')} · {rate(latest.monthly_pct)}
      </p>}
    </Card>
    <PeriodInflation range={range} />
  </section>
  const cards = [
    { label: 'Öncü aylık değişim', value: rate(current.monthly_pct), detail: previewStatus(current.status) },
    { label: 'Önceki aylık değişim', value: rate(previous?.monthly_pct), detail: formatPeriod(current.previous, 'long') },
    { label: 'Ortak TÜİK ağırlık kapsamı', value: formatPercent(current.common_coverage_pct) },
    { label: 'Takip edilen ürün serisi', value: formatNumber(current.tracked_product_series) },
    { label: 'Sepete giren / dışarıda kalan kalem', value: `${formatNumber(current.common_items)} / ${formatNumber(current.excluded_items)}` },
  ]
  return <section className="flex flex-col gap-3" aria-labelledby="preview-heading">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h2 id="preview-heading" className="text-sm font-semibold text-navy">Öncü enflasyon göstergeleri</h2>
      <label className="text-xs text-muted">Karşılaştırma ayı{' '}
        <select className="rounded border border-border p-1" value={current.current}
          onChange={(event) => setMonth(event.target.value)}>
          {available.map((row) => <option key={row.current} value={row.current}>{formatPeriod(row.current, 'long')}</option>)}
        </select>
      </label>
    </div>
    <p className="text-xs text-muted">
      {formatPeriod(current.previous, 'long')} – {formatPeriod(current.current, 'long')}
      {' · Son gözlem '}{current.observed_through ? formatDate(current.observed_through) : '—'}
      {' · Hesaplama kesimi '}{current.observation_cutoff ? formatDate(current.observation_cutoff) : '—'}
      {' · Son başarılı hesaplama '}{current.calculated_at ? formatDateTime(current.calculated_at) : '—'}
    </p>
    {latest && current.current !== latest.current && <p className="text-xs text-muted">
      Son öncü aylık değişim · {formatPeriod(latest.current, 'long')} · {rate(latest.monthly_pct)}
    </p>}
    <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5">
      {cards.map(({ label, value, detail }) => <Card key={label} className="p-5">
        <h3 className="text-xs text-muted">{label}</h3>
        <p className="num mt-2 text-2xl font-semibold text-navy">{value}</p>
        {detail && <p className="mt-1 text-xs text-muted">{detail}</p>}
      </Card>)}
    </div>
    <PreliminaryCoverageDetails comparison={current} />
    <HeadlineIndex month={current.current} />
    <PeriodInflation range={range} />
    <Card>
      <CardHeader title="Öncü aylık değişim karşılaştırması"
        description="Her ay kendi ortak sepetiyle hesaplanır. Ay içi sonuçlar geçicidir." />
      <div className="p-3">
        <InflationTrendChart data={data.map((row) => ({
          period: row.current, monthly: row.monthly_pct, index: null, annual: null,
        }))} metric="monthly" height={240}
          comparisonStatus={Object.fromEntries(data.map((row) => [row.current, previewStatus(row.status)]))} />
      </div>
    </Card>
  </section>
}

import { useState } from 'react'
import useSWR from 'swr'
import { useSearchParams } from 'react-router-dom'
import { useDateRange } from '@/context/DateRangeContext'
import { formatDate, formatDateTime, formatNumber, formatPercent, formatPeriod, formatSignedPercent } from '@/lib/format'
import { getPreliminaryInflation, getResearchSeries } from '@/services/preliminaryInflation'
import { previewMonths, previewStatus } from '@/services/previewPresentation'
import { previewPeriodMonths } from '@/services/previewPeriods'
import { fencedPublication } from '@/services/technicalPublication'
import { addMonths } from '@/lib/utils'
import type { DateRange } from '@/types'
import { InflationTrendChart } from '@/components/charts/InflationTrendChart'
import { Card, CardHeader } from '@/components/ui/Card'
import { ErrorState, PublicationStale, Skeleton } from '@/components/ui/States'
import { PreliminaryCoverageDetails } from './CoverageDetails'
import { ResearchIndexPanel } from './ResearchIndexPanel'

export function PreliminaryDashboard() {
  const { range, previewUnavailable } = useDateRange()
  const [params] = useSearchParams()
  const month = params.get('ay') ?? undefined
  if (previewUnavailable) return <Card className="p-5">Henüz doğrulanmış öncü hesaplama çıktısı yok.</Card>
  if (!range) return <Skeleton className="h-40" />
  return <PreviewComparisons key={`${range.start}:${range.end}:${month}`} range={range} initialMonth={month} />
}

function PreviewComparisons({ range, initialMonth }: { range: DateRange; initialMonth?: string }) {
  const [month, setMonth] = useState(initialMonth)
  const [showRmsHistory, setShowRmsHistory] = useState(false)
  const { meta } = useDateRange()
  const { data: result, error, mutate } = useSWR(['preview-comparisons', range.start, range.end, range.preset], async () => {
    const verified = await fencedPublication({ start: addMonths(range.start, -previewPeriodMonths(range.preset)), end: range.end },
      (observe) => Promise.all([getPreliminaryInflation(range, observe), getResearchSeries(range)]))
    const [comparisons, series] = verified.data
    const revisions = new Map(verified.revisions.map(({ period, digest }) => [period, digest]))
    if (series.status !== (verified.stale ? 'stale' : 'current') ||
        series.data.length !== comparisons.length || series.data.some(({ period, primary, alternative }) => {
      const digest = revisions.get(period) ?? null
      const row = comparisons.find((comparison) => comparison.current === period)
      return primary.revision_digest !== digest || alternative.revision_digest !== digest ||
        primary.monthly_pct !== (row?.jevons?.monthly_pct ?? null) ||
        alternative.monthly_pct !== (row?.monthly_pct ?? null) ||
        (!!row?.observation_cutoff && primary.observation_cutoff !== row.observation_cutoff)
    })) throw new Error('Aylık karşılaştırma ile endeks serisi aynı yayın revizyonuna ait değil.')
    return { ...verified, comparisons, series: series.data }
  }, { shouldRetryOnError: false })
  if (error) return <ErrorState error={error} onRetry={() => void mutate()} />
  if (!result) return <Skeleton className="h-40" />
  const data = result.comparisons
  const { available, current, previous, latest } = previewMonths(data, month)
  const rate = (value: number | null | undefined) => value == null ? '—' : formatSignedPercent(value)
  if (!current) return <section className="flex flex-col gap-3">
    <PublicationStale stale={result.stale} />
    <Card className="p-5">
      <p>Seçilen aralıkta öncü aylık sonuç yok.</p>
      {latest && <p className="text-xs text-muted">
        Son öncü aylık değişim · Jevons · {formatPeriod(latest.current, 'long')} · {rate(latest.jevons?.monthly_pct)}
      </p>}
    </Card>
    <ResearchIndexPanel range={range} months={result.series} stamp={result.stamp} refresh={() => void mutate()} />
  </section>
  const cards = [
    { label: 'Öncü aylık değişim · Jevons', value: rate(current.jevons?.monthly_pct),
      detail: `${formatPeriod(current.current, 'long')} · ${current.jevons?.monthly_pct == null
        ? 'Uzlaştırılmış Jevons sonucu bulunmuyor' : previewStatus(current.status, current.engine_month_complete)}` },
    { label: 'Alternatif tahmin · RMS', value: rate(current.monthly_pct),
      detail: `${formatPeriod(current.current, 'long')} · Deneysel gösterge` },
    { label: 'Önceki aylık değişim · Jevons', value: rate(previous?.jevons?.monthly_pct), detail: formatPeriod(current.previous, 'long') },
    { label: 'Ortak TÜİK ağırlık kapsamı', value: formatPercent(current.common_coverage_pct) },
    { label: 'Takip edilen ürün serisi', value: formatNumber(current.tracked_product_series) },
    { label: 'Sepete giren / dışarıda kalan kalem', value: `${formatNumber(current.common_items)} / ${formatNumber(current.excluded_items)}` },
  ]
  return <section className="flex flex-col gap-3" aria-labelledby="preview-heading">
    <PublicationStale stale={result.stale} />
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
    </p>
    {!!current.provisional_ingestion_recoveries?.length && (
      <p className="text-xs text-muted">
        Geçici veri kurtarma · Kapsam ve katalog tamamlanması bağımsız olarak doğrulanmadı.
        Bu aylık sonuç araştırma endeksinde yalnızca geçici bir seviyeye dayanak olabilir.
        {' '}{current.provisional_ingestion_recoveries.map((run) =>
          `${run.schema_name} ${run.failed_run_id} → ${run.recovery_run_id}`).join(' · ')}
      </p>
    )}
    {current.research_weights && (
      <p className="text-xs text-muted">
        {current.research_weights.status === 'previous_year_preview'
          ? `Geçici aylık araştırma tahmini · ${current.research_weights.year} sepet ağırlıkları · Endeks zincirine dahil edilmez.`
          : `${current.research_weights.year} sepet ağırlıkları`}
        {' '}Ağırlık kimliği <code title={current.research_weights.identity}>{current.research_weights.identity.slice(0, 12)}</code>
      </p>
    )}
    <dl className="grid gap-x-5 gap-y-2 rounded-lg bg-surface-muted px-4 py-3 text-xs sm:grid-cols-3">
      {[
        ['Son veri alımı', meta?.lastSuccessfulIngestion ? formatDateTime(meta.lastSuccessfulIngestion) : '—'],
        ['Seçili yayının hesaplama zamanı', current.calculated_at ? formatDateTime(current.calculated_at) : '—'],
        [`Veri kesimi · ${formatPeriod(current.current, 'long')}`,
          current.observation_cutoff ? formatDate(current.observation_cutoff) : '—'],
      ].map(([label, value]) => <div key={label}>
        <dt className="text-muted">{label}</dt>
        <dd className="num mt-0.5 font-medium text-navy">{value}</dd>
      </div>)}
    </dl>
    {latest && current.current !== latest.current && <p className="text-xs text-muted">
      Son öncü aylık değişim · Jevons · {formatPeriod(latest.current, 'long')} · {rate(latest.jevons?.monthly_pct)}
    </p>}
    <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
      {cards.map(({ label, value, detail }) => <Card key={label} className="p-5">
        <h3 className="text-xs text-muted">{label}</h3>
        <p className="num mt-2 text-2xl font-semibold text-navy">{value}</p>
        {detail && <p className="mt-1 text-xs text-muted">{detail}</p>}
      </Card>)}
    </div>
    <PreliminaryCoverageDetails comparison={current} />
    <ResearchIndexPanel range={range} month={current.current} months={result.series} stamp={result.stamp}
      refresh={() => void mutate()} />
    <Card>
      <CardHeader title={showRmsHistory ? 'Alternatif aylık değişim · RMS' : 'Öncü aylık değişim · Jevons'}
        description="Her ay kendi ortak sepetiyle hesaplanır. Ay içi sonuçlar geçicidir." />
      <label className="px-4 text-xs text-muted">
        <input type="checkbox" checked={showRmsHistory} onChange={(event) => setShowRmsHistory(event.target.checked)} />
        {' '}Deneysel RMS geçmişini göster
      </label>
      <div className="p-3">
        <InflationTrendChart data={data.map((row) => ({
          period: row.current, monthly: (showRmsHistory ? row.monthly_pct : row.jevons?.monthly_pct) ?? null,
          index: null, annual: null,
        }))} metric="monthly" height={240}
          comparisonStatus={Object.fromEntries(data.map((row) => [row.current, previewStatus(row.status, row.engine_month_complete)]))} />
      </div>
    </Card>
  </section>
}

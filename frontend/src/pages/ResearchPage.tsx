import { lazy, useState } from 'react'
import useSWR from 'swr'
import { Link, useSearchParams } from 'react-router-dom'
import { useDateRange } from '@/context/DateRangeContext'
import { usePublicationMonth } from '@/hooks/usePublicationMonth'
import { PublicationHeader, PublicationState } from '@/components/research/PublicationHeader'
import { ExplorerRankings } from '@/components/explorer/ExplorerRankings'
import { ExplorerStale, Metric } from '@/components/explorer/ExplorerResults'
import { HeadlineSeriesChart } from '@/components/charts/HeadlineSeriesChart'
import { InflationTrendChart } from '@/components/charts/InflationTrendChart'
import { EmptyState, ErrorState, LoadingState } from '@/components/ui/States'
import { formatDate, formatDateTime, formatNumber, formatPercent, formatPeriod, formatSignedPercent } from '@/lib/format'
import { addMonths } from '@/lib/utils'
import type { ExplorerRevision } from '@/services/explorerApi'
import { getResearchSeries, type ResearchIndicator } from '@/services/preliminaryInflation'
import { headlineLevelLabel } from '@/services/previewPresentation'
import { explorerUrl } from '@/services/explorerPresentation'
import type { DateRange } from '@/types'

const TechnicalResearch = lazy(() => import('@/components/dashboard/PreliminaryDashboard')
  .then((module) => ({ default: module.PreliminaryDashboard })))
const CHART_RANGES = [3, 6, 12, 24, 36]

export function ResearchPage() {
  const [params] = useSearchParams()
  const month = params.get('ay')
  if (params.get('gorunum') === 'teknik') return <>
    <Link className="footer-link mb-4 inline-block text-sm"
      to={month ? '/arastirma?ay=' + encodeURIComponent(month) : '/arastirma'}>Araştırma yayınına dön</Link>
    <TechnicalResearch />
  </>
  return <ResearchPublication />
}

function ResearchPublication() {
  const selection = usePublicationMonth()
  const [months, setMonths] = useState(6)
  const { meta } = useDateRange()
  const { period, selected } = selection
  return <div className="space-y-6">
    <PublicationHeader title="Araştırma ve analiz"
      description="Jevons aylık fiyat değişimini, araştırma endeksini ve yayımlanan sepetin kapsamını birlikte inceleyin."
      selection={selection}
      actions={<label className="flex flex-col gap-1 text-xs text-muted">Grafik aralığı
        <select className="ui-field" value={months} onChange={(event) => setMonths(Number(event.target.value))}>
          {CHART_RANGES.map((count) => <option value={count} key={count}>{count} ay</option>)}
        </select>
      </label>} />
    <PublicationState selection={selection}>
      {selected && <ResearchWindow
        range={{ start: addMonths(period, 1 - months), end: period }}
        selected={selected} lastIngestion={meta?.lastSuccessfulIngestion}
        refresh={() => void selection.revision.mutate()} />}
    </PublicationState>
    <nav aria-label="Araştırma bağlantıları" className="flex flex-wrap gap-x-5 gap-y-2 border-t border-border pt-4 text-sm">
      <Link to={explorerUrl(undefined, period)} className="footer-link">Kalemleri keşfet</Link>
      <Link to={'/arastirma?gorunum=teknik' + (period ? '&ay=' + period : '')} className="footer-link">Teknik araştırma görünümü</Link>
      <Link to="/hakkinda" className="footer-link">Yöntem ve sınırlamalar</Link>
    </nav>
  </div>
}

function ResearchWindow({ range, selected, lastIngestion, refresh }: {
  range: Pick<DateRange, 'start' | 'end'>; selected: ExplorerRevision; lastIngestion?: string | null; refresh: () => void
}) {
  const { digest, provenance } = selected.revision
  const { data, error, mutate } = useSWR(['publication-research-series', range.start, range.end, digest], async () => {
    let stale = false
    const months = await getResearchSeries(range, (headers) => {
      stale = headers.get('X-Inflation-History-Status') === 'stale'
    })
    return { months, stale }
  })
  if (error) return <ErrorState error={error} onRetry={() => void mutate()} />
  if (!data) return <LoadingState />
  const month = data.months.find((entry) => entry.period === selected.period)
  if (!month || month.primary.revision_digest !== digest || month.alternative.revision_digest !== digest) return <ErrorState
    error={new Error('Araştırma serisi seçili yayın revizyonuyla eşleşmiyor.')}
    onRetry={() => { refresh(); void mutate() }} />
  const points = data.months.map((entry) => entry.primary)
  const primary = month.primary
  const indexBase = points.find((row) => row.level !== null)?.base_period
  return <>
    <ExplorerStale stale={data.stale} />
    <section className="rounded-xl border border-border bg-surface p-5 sm:p-7">
      <h2 className="text-xl font-semibold tracking-tight">Yayımlanan aylık sonuç</h2>
      <p className="mt-2 text-sm text-muted">{formatPeriod(primary.previous_period, 'long')} – {formatPeriod(primary.period, 'long')} · Birincil yöntem Jevons</p>
      <p className="num mt-3 text-4xl font-semibold text-navy">{formatSignedPercent(primary.monthly_pct)}</p>
      <dl className="mt-5 grid grid-cols-2 gap-4 border-t border-border pt-4 sm:grid-cols-4">
        <Metric label="Ortak ağırlık kapsamı" formatted={formatPercent(primary.coverage_pct)} />
        <Metric label="Karşılaştırılabilir kalem" formatted={formatNumber(primary.common_items)} />
        <Metric label="Araştırma endeksi" formatted={formatNumber(primary.level, 2)} />
        <Metric label="Endeks durumu" formatted={headlineLevelLabel(primary.status, !!primary.recovery_dependencies?.length)} />
      </dl>
      {primary.research_weights?.status === 'previous_year_preview' && <p className="mt-3 text-sm text-warn">
        Geçici tahmin · {primary.research_weights.year} sepet ağırlıkları kullanıldı.
      </p>}
      {!!primary.provisional_ingestion_recoveries?.length && <p className="mt-3 text-sm text-warn">
        Veri kurtarma kapsamı bağımsız doğrulanmadı.{' '}
        {primary.provisional_ingestion_recoveries.map((run) => `${run.schema_name} ${run.failed_run_id} → ${run.recovery_run_id}`).join(' · ')}
      </p>}
      <dl className="mt-5 grid gap-3 border-t border-border pt-4 sm:grid-cols-3">
        <Metric label="Gözlem kesimi" formatted={formatDate(provenance.observation_cutoff)} />
        <Metric label="Hesaplama zamanı" formatted={formatDateTime(provenance.calculated_at)} />
        <Metric label="Son başarılı veri alımı" formatted={lastIngestion ? formatDateTime(lastIngestion) : '—'} />
      </dl>
    </section>

    <section className="grid gap-5 xl:grid-cols-2">
      <div className="min-w-0 rounded-xl border border-border bg-surface p-5 sm:p-6">
        <h2 className="mb-3 text-lg font-semibold">Aylık fiyat değişimi · Jevons</h2>
        {points.some((row) => row.monthly_pct !== null)
          ? <InflationTrendChart data={points.map((row) => ({ period: row.period, monthly: row.monthly_pct, annual: null, index: null }))}
            comparisonStatus={Object.fromEntries(points.map((row) => [row.period, row.observation_status === 'open' ? 'Ay içi gözlemler' : '']))}
            metric="monthly" height={285} showAverage={false} />
          : <EmptyState title="Aylık geçmiş bulunmuyor" />}
      </div>
      <div className="min-w-0 rounded-xl border border-border bg-surface p-5 sm:p-6">
        <h2 className="mb-1 text-lg font-semibold">Araştırma endeksi · Jevons</h2>
        {indexBase && <p className="mb-3 text-sm text-muted">Baz dönem · {formatPeriod(indexBase, 'long')} = 100</p>}
        {indexBase ? <HeadlineSeriesChart points={points} methodLabel="Jevons" />
          : <EmptyState title="Bu aralıkta yayımlanmış endeks seviyesi yok" />}
      </div>
    </section>
    <details className="rounded-xl border border-border bg-surface p-5">
      <summary className="cursor-pointer font-semibold text-accent">Aylık değerler ve deneysel RMS karşılaştırması</summary>
      <p className="my-3 text-sm text-muted">RMS, daha büyük fiyat oranlarına duyarlı deneysel bir göstergedir. Her iki seri kendi yayımlanan değerlerini gösterir.</p>
      <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="Aylık yöntem karşılaştırması">
        <table className="w-full text-left text-sm">
          <caption className="sr-only">Aylık değişim ve Jevons araştırma endeksi</caption>
          <thead><tr><th scope="col">Dönem</th><th scope="col">Jevons (%)</th><th scope="col">Endeks</th><th scope="col">RMS (%)</th></tr></thead>
          <tbody>{data.months.map((row) => <tr key={row.period} className="border-t border-border">
            <th scope="row" className="py-2 pr-2 font-medium">{formatPeriod(row.period)}</th>
            <td className="num pr-2">{formatSignedPercent(row.primary.monthly_pct)}</td>
            <td className="num pr-2">{formatNumber(row.primary.level, 2)}</td>
            <td className="num">{formatSignedPercent(row.alternative.monthly_pct)}</td>
          </tr>)}</tbody>
        </table>
      </div>
    </details>
    <ExplorerRankings period={range.end} digest={digest} refresh={refresh} />
    <RevisionDetails selected={selected} primary={primary} />
  </>
}

function RevisionDetails({ selected, primary }: { selected: ExplorerRevision; primary: ResearchIndicator }) {
  const { revision, superseded } = selected
  const origin = revision.provenance
  return <details className="rounded-xl border border-border bg-surface p-5">
    <summary className="cursor-pointer font-semibold text-accent">Yayın kanıtı ve revizyon geçmişi</summary>
    <dl className="my-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
      <Metric label="Kabul edilen revizyon" formatted={String(revision.number)} />
      <Metric label="Yayına kabul zamanı" formatted={formatDateTime(revision.accepted_at)} />
      <Metric label="Hesap referans dönemi" formatted={formatPeriod(origin.reference_period, 'long')} />
      <Metric label="Ağırlık yılı" formatted={origin.weight_year?.toString() ?? '—'} />
      <Metric label="Jevons etkin sepet ağırlığı" formatted={formatPercent(primary.effective_weight_pct)} />
      <Metric label="Arşiv doğrulama türü" formatted={origin.archive_guarantee === 'full_reconciliation' ? 'Tam uzlaştırma' : 'Metadata tabanlı araştırma önizlemesi'} />
    </dl>
    {origin.weight_version && <p className="break-all text-xs text-muted">Ağırlık kimliği <code>{origin.weight_version}</code></p>}
    {superseded.length > 0
      ? <ul className="mt-3 divide-y divide-border text-sm">
        {superseded.slice().reverse().map((row) => <li key={row.digest} className="flex flex-wrap justify-between gap-1 py-2">
          <span>Önceki revizyon {row.number}</span><span>{formatDateTime(row.accepted_at)}</span>
        </li>)}
      </ul>
      : <p className="mt-3 text-sm text-muted">Bu aya ait önceki revizyon kaydı yok.</p>}
  </details>
}

import { ArrowDownRight, ArrowRight, ArrowUpRight, Bus, House, Pill, Search, Shirt, Smartphone, Utensils } from 'lucide-react'
import { Link } from 'react-router-dom'
import useSWR from 'swr'
import { HeadlineSeriesChart } from '@/components/charts/HeadlineSeriesChart'
import { ErrorState, PublicationStale, Skeleton } from '@/components/ui/States'
import { DATE_RANGE_PRESETS, useDateRange } from '@/context/DateRangeContext'
import { formatDate, formatNumber, formatPercent, formatPeriod, formatPoints, formatSignedPercent } from '@/lib/format'
import { addMonths } from '@/lib/utils'
import { getHomepageCategories, getHomepageContributions, type HomepageCoicopRow } from '@/services/homepageApi'
import { explorerUrl } from '@/services/explorerPresentation'
import { latestJevons, matchesHomepageRevision, publicationLabel } from '@/services/homepagePresentation'
import { getPreviewHistoryMeta, getResearchSeries, type ResearchIndicator } from '@/services/preliminaryInflation'
import type { DateRange } from '@/types'

const everyday = [
  { code: '01', label: 'Gıda', Icon: Utensils },
  { code: '04', label: 'Konut', Icon: House },
  { code: '07', label: 'Ulaştırma', Icon: Bus },
  { code: '03', label: 'Giyim', Icon: Shirt },
  { code: '08', label: 'Haberleşme', Icon: Smartphone },
  { code: '06', label: 'Sağlık', Icon: Pill },
]

function ResearchChart({ points, pending, failed }: { points: ResearchIndicator[]; pending: boolean; failed: boolean }) {
  const { preset, setPreset } = useDateRange()
  const base = points.find((point) => point.base_period)?.base_period
  const hasLevels = points.some((point) => point.level !== null)
  return (
    <section aria-labelledby="home-index" className="min-w-0 border-t border-border bg-surface px-5 py-6 sm:p-8 lg:border-t-0 lg:border-l">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 id="home-index" className="text-xl font-semibold tracking-tight text-navy sm:text-2xl">Araştırma endeksi</h2>
          {base && <p className="mt-1 text-sm text-muted">Baz dönem · {formatPeriod(base, 'long')} = 100</p>}
        </div>
        <label className="flex items-center gap-2 text-xs text-muted">
          Grafik aralığı
          <select className="ui-field" value={preset} onChange={(event) => {
            const option = DATE_RANGE_PRESETS.find(({ value }) => value === event.target.value)
            if (option) setPreset(option.value)
          }}>
            {DATE_RANGE_PRESETS.filter((option) => option.value !== 'ALL').map((option) =>
              <option key={option.value} value={option.value}>{option.label}</option>)}
          </select>
        </label>
      </div>
      <div className="mt-5">
        {pending ? <Skeleton className="h-64" />
          : hasLevels ? <HeadlineSeriesChart points={points} methodLabel="Jevons" />
            : <p className="rounded-control bg-surface-muted p-4 text-sm text-muted">
              {failed ? 'Endeks verisi yüklenemedi.' : 'Bu aralıkta yayımlanmış endeks seviyesi bulunmuyor.'}
            </p>}
      </div>
      {hasLevels && <details className="mt-3 border-t border-border pt-2 text-sm">
        <summary className="min-h-8 cursor-pointer py-1 font-medium text-accent">Aylık endeks değerleri</summary>
        <table className="mt-2 w-full text-left text-sm">
          <caption className="sr-only">Döneme göre Jevons araştırma endeksi</caption>
          <thead><tr><th scope="col">Dönem</th><th scope="col">Endeks</th><th scope="col">Durum</th></tr></thead>
          <tbody>{points.map((point) => <tr className="border-t border-border" key={point.period}>
            <th scope="row" className="py-2 font-medium">{formatPeriod(point.period)}</th>
            <td className="num py-2">{formatNumber(point.level, 2)}</td>
            <td className="py-2">{point.level === null ? 'Veri yok' : point.status === 'provisional' ? 'Geçici' : 'Kabul edilen seviye'}</td>
          </tr>)}</tbody>
        </table>
      </details>}
    </section>
  )
}

function Hero({ point, points, pending, failed }: {
  point?: ResearchIndicator; points: ResearchIndicator[]; pending: boolean; failed: boolean
}) {
  return (
    <section className="overflow-hidden rounded-2xl border border-border bg-surface-muted lg:grid lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
      <div className="px-5 pt-6 pb-5 sm:p-8 xl:px-10 xl:py-9">
        <h1 className="max-w-[19ch] text-[clamp(1.65rem,3.4vw,3rem)] leading-[1.1] font-semibold tracking-tight text-navy">
          Ekonomiyi verilerle anlayın.
        </h1>
        <div className="mt-6 border-t border-border pt-4 sm:mt-7">
          <p className="text-sm font-semibold text-ink">Aylık enflasyon tahmini</p>
          {pending ? <div role="status" className="mt-3"><span className="sr-only">Aylık sonuç yükleniyor</span><Skeleton className="h-16 w-40" /></div>
            : <p className="num mt-1 text-[clamp(2.65rem,7vw,5.5rem)] leading-none font-semibold tracking-[-0.055em] text-navy">
              {formatSignedPercent(point?.monthly_pct)}
            </p>}
          {point ? <>
            <p className="mt-3 text-sm font-medium text-navy">{formatPeriod(point.previous_period, 'long')} – {formatPeriod(point.period, 'long')}</p>
            <p className="mt-1 text-sm text-muted">{publicationLabel(point)} · Veri kesimi {point.observation_cutoff ? formatDate(point.observation_cutoff) : '—'}</p>
          </> : !pending && <p className="mt-3 text-sm text-muted">
            {failed ? 'Aylık sonuç yüklenemedi.' : 'Yayımlanmış aylık Jevons sonucu bulunmuyor.'}
          </p>}
          <p className="mt-3 max-w-[44ch] text-sm leading-relaxed text-muted">İki ayda da karşılaştırılabilen tüketim kalemlerindeki fiyat değişimini gösterir.</p>
          {!!point?.provisional_ingestion_recoveries?.length && <p className="mt-2 text-sm text-warn">Veri kurtarma kapsamı henüz bağımsız olarak doğrulanmadı.</p>}
          {point?.research_weights?.status === 'previous_year_preview' && <p className="mt-2 text-sm text-warn">
            Geçici tahmin · {point.research_weights.year} sepet ağırlıkları
          </p>}
        </div>
        <dl className="mt-5 grid grid-cols-2 gap-3 border-t border-border pt-4">
          <div><dt className="text-xs text-muted">Ortak sepet kapsamı</dt><dd className="num mt-1 text-lg font-semibold">{formatPercent(point?.coverage_pct)}</dd></div>
          <div><dt className="text-xs text-muted">Karşılaştırılan kalem</dt><dd className="num mt-1 text-lg font-semibold">{formatNumber(point?.common_items)}</dd></div>
        </dl>
      </div>
      <ResearchChart points={points} pending={pending} failed={failed} />
    </section>
  )
}

function Everyday({ point, refresh }: { point: ResearchIndicator; refresh: () => void }) {
  const { data: result, error, mutate } = useSWR(['home-coicop', point.period, point.revision_digest],
    () => getHomepageCategories(point.period))
  const data = result?.data
  const mismatch = data?.some((row) => !matchesHomepageRevision(row, point))
  const rows = new Map(data?.map((row) => [row.code, row]))
  return <section aria-labelledby="home-everyday">
    <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-2">
      <div>
        <h2 id="home-everyday" className="text-2xl font-semibold tracking-tight sm:text-3xl">Günlük hayatın enflasyonu</h2>
        <p className="mt-1 text-sm text-muted">{formatPeriod(point.period, 'long')} · Aylık fiyat değişimi</p>
      </div>
      <Link to={`/kategoriler?ay=${point.period}`} className="footer-link inline-flex min-h-9 items-center gap-2 text-sm font-medium">
        Tüm kategoriler <ArrowRight size={15} aria-hidden="true" />
      </Link>
    </div>
    <PublicationStale stale={result?.stale ?? false} />
    {mismatch ? <ErrorState error={new Error('Kategori sonuçları seçili yayınla eşleşmiyor.')}
      onRetry={() => { refresh(); void mutate() }} />
      : error ? <ErrorState error={error} onRetry={() => void mutate()} />
      : data && !rows.size ? <p className="mt-4 text-sm text-muted">Bu yayınla eşleşen kategori sonuçları bulunamadı.</p>
      : <ul className="mt-4 grid gap-px overflow-hidden rounded-xl border border-border bg-border sm:grid-cols-2 lg:grid-cols-3">
        {everyday.map(({ code, label, Icon }) => {
          const row = rows.get(code)
          const value = row?.monthly_inflation_pct
          return <li key={code} className="min-w-0 bg-surface">
            <Link to={`/kategoriler/${code}?ay=${point.period}`}
              className="flex min-h-18 items-center gap-3 px-4 py-3 hover:bg-accent-soft focus-visible:-outline-offset-2">
              <Icon size={20} className="shrink-0 text-accent" aria-hidden="true" />
              <span className="min-w-0 flex-1 text-sm font-medium">{label}
                {value != null && row?.rate_basis === 'published_category_items' &&
                  <span className="block text-xs font-normal text-muted">Kategori sepeti</span>}
              </span>
              {data ? <span className={`num shrink-0 text-base font-semibold ${(value ?? 0) > 0 ? 'text-up' : (value ?? 0) < 0 ? 'text-down' : 'text-navy'}`}>
                {formatSignedPercent(value)}
              </span> : <Skeleton className="h-5 w-12" />}
            </Link>
          </li>
        })}
      </ul>}
  </section>
}

function MoversList({ rows, positive }: { rows: HomepageCoicopRow[]; positive: boolean }) {
  const Icon = positive ? ArrowUpRight : ArrowDownRight
  return <div className="min-w-0">
    <h3 className="flex items-center gap-2 text-sm font-semibold">
      <Icon size={17} className={positive ? 'text-up' : 'text-down'} aria-hidden="true" />
      {positive ? 'Yukarı çekenler' : 'Aşağı çekenler'}
    </h3>
    {rows.length ? <ol className="mt-2 divide-y divide-border border-t border-border">
      {rows.map((row) => <li key={row.code} className="flex items-start justify-between gap-3 py-2.5 text-sm">
        <span className="min-w-0 break-words">{row.name_tr}</span>
        <span className={`num shrink-0 font-semibold ${positive ? 'text-up' : 'text-down'}`}>{formatPoints(row.contribution_pp)}</span>
      </li>)}
    </ol> : <p className="mt-3 text-sm text-muted">Bu yönde yayımlanmış katkı bulunmuyor.</p>}
  </div>
}

function Movers({ point, refresh }: { point: ResearchIndicator; refresh: () => void }) {
  const { data: result, error, mutate } = useSWR(['home-contributions', point.period, point.revision_digest],
    () => getHomepageContributions(point.period))
  const data = result?.data
  const matches = (row: HomepageCoicopRow) => matchesHomepageRevision(row, point) && row.contribution_pp !== null
  const mismatch = data && (data.period !== point.period || [...data.positive, ...data.negative].some((row) => !matches(row)))
  return <section aria-labelledby="home-contributions" className="rounded-xl border border-border bg-surface p-5 sm:p-7">
    <h2 id="home-contributions" className="text-xl font-semibold tracking-tight sm:text-2xl">Enflasyonu en çok etkileyen kalemler</h2>
    <p className="mt-2 text-sm leading-relaxed text-muted">Aylık Jevons sonucuna katkı, yüzde puan cinsinden.</p>
    <PublicationStale stale={result?.stale ?? false} />
    {mismatch ? <ErrorState error={new Error('Katkı sıralaması seçili yayınla eşleşmiyor.')}
      onRetry={() => { refresh(); void mutate() }} />
      : error ? <ErrorState error={error} onRetry={() => void mutate()} />
      : !data ? <Skeleton className="mt-4 h-20" />
        : data.contribution_unavailable_reason ? <p className="mt-4 text-sm text-muted">Bu yayın için doğrulanmış katkı sıralaması bulunmuyor.</p>
          : <div className="mt-5 grid gap-5 lg:grid-cols-2">
            <MoversList rows={data.positive} positive />
            <MoversList rows={data.negative} positive={false} />
          </div>}
  </section>
}

export function PublicHomepage() {
  const { range, metaError, retryMeta, previewUnavailable } = useDateRange()
  const { data: history } = useSWR('preview-history-meta', getPreviewHistoryMeta)
  return range ? <HomepagePublication range={range} first={history?.first} />
    : <div className="space-y-6">
      <Hero points={[]} pending={!previewUnavailable && !metaError} failed={!!metaError} />
      {!!metaError && <ErrorState error={metaError} onRetry={retryMeta} />}
      <Discovery />
    </div>
}

function HomepagePublication({ range, first }: { range: DateRange; first?: string | null }) {
  const { data, error, mutate } = useSWR(['research-series', range.start, range.end], () => getResearchSeries(range))
  const points = data?.data.map((month) => month.primary) ?? []
  const inRange = latestJevons(points)
  const earlier = data && !inRange && first && first < range.start
    ? { ...range, start: first, end: addMonths(range.start, -1) } : null
  const fallback = useSWR(earlier ? ['research-series', earlier.start, earlier.end] : null,
    () => earlier ? getResearchSeries(earlier) : undefined)
  const latest = inRange ?? latestJevons(fallback.data?.data.map((month) => month.primary) ?? [])
  const pending = (!data && !error) || (!!earlier && !fallback.data && !fallback.error)
  const refresh = () => { void mutate(); if (earlier) void fallback.mutate() }

  return <div className="space-y-8 sm:space-y-10">
    <PublicationStale stale={!!(data?.stale || fallback.data?.stale)} />
    <Hero point={latest} points={points} pending={pending} failed={!!(error || fallback.error)} />
    {(error || fallback.error) && <ErrorState error={error || fallback.error}
      onRetry={() => { if (error) void mutate(); else void fallback.mutate() }} />}
    {latest && <Everyday point={latest} refresh={refresh} />}
    <div className={latest ? 'grid gap-4 xl:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]' : ''}>
      {latest && <Movers point={latest} refresh={refresh} />}
      <Discovery period={latest?.period} />
    </div>
  </div>
}

function Discovery({ period }: { period?: string }) {
  return <section className="rounded-xl border border-border bg-accent-soft p-5 sm:p-7">
    <Search size={21} className="text-accent" aria-hidden="true" />
    <h2 className="mt-3 text-xl font-semibold tracking-tight sm:text-2xl">Merak ettiğiniz kalemin enflasyonu ne kadar?</h2>
    <p className="mt-2 text-sm leading-relaxed text-muted">Süt, ekmek veya benzin gibi tüketim kalemlerini arayın.</p>
    <Link to={explorerUrl(undefined, period)} className="ui-button mt-4 inline-flex gap-2">
      Enflasyonu keşfet <ArrowRight size={16} aria-hidden="true" />
    </Link>
    <Link to="/fiyatlar" className="footer-link mt-3 flex min-h-8 w-fit items-center text-sm font-medium">Mağaza fiyat gözlemleri</Link>
  </section>
}

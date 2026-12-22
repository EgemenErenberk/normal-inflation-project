import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import useSWR from 'swr'
import {
  Bar, BarChart, CartesianGrid, Cell, Line, LineChart, ReferenceLine,
  ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'
import type { DateRange } from '@/types'
import { useDateRange } from '@/context/DateRangeContext'
import { formatDate, formatDateTime, formatNumber, formatPercent, formatPeriod, formatPoints, formatSignedPercent } from '@/lib/format'
import { getCategoryDetail, getCategorySummaries, type CategoryDetail, type CategoryPeriod, type CategorySummary } from '@/services/categoryInflation'
import { categoryChartData, categoryPanelState, type HistoricalMetric } from '@/services/categoryPresentation'
import { Card, CardHeader } from '@/components/ui/Card'
import { EmptyState, ErrorState, PublicationStale, Skeleton } from '@/components/ui/States'
import { Sparkline } from '@/components/ui/Sparkline'
import { PageIntro } from '@/components/layout/PageIntro'
import { explorerUrl } from '@/services/explorerPresentation'
import { PeriodInflation } from '@/components/dashboard/PeriodInflation'
import { previewPeriodMonths } from '@/services/previewPeriods'
import { fencedPublication, type PublicationStamp } from '@/services/technicalPublication'
import { addMonths } from '@/lib/utils'

const STATUS: Record<CategoryPeriod['calculation_status'], string> = {
  complete: 'Tamamlandı', preliminary: 'Öncü · dönem henüz tamamlanmadı veya doğrulanmadı',
  partial_coverage: 'Kısmi kapsam', insufficient_data: 'Karşılaştırılabilir veri yetersiz', unavailable: 'Hesaplama çıktısı yok',
}
const REASONS: Record<string, string> = {
  missing_observations: 'Bir ayda fiyat gözlemi yok',
  observation_threshold: 'Gözlem eşiği karşılanmadı',
  insufficient_matches: 'Geçerli ürün eşleşmesi yetersiz',
  outliers_below_match_threshold: 'Uç fiyat oranları elenince eşleşme eşiği karşılanmadı',
}
const COLORS = ['#9f1239', '#0369a1', '#047857', '#7c3aed', '#a16207']
const percent = (value: number | null) => value == null ? '—' : formatSignedPercent(Math.abs(value) < 0.005 ? 0 : value)
const tone = (value: number | null) => value == null || Math.abs(value) < 0.005 ? 'text-navy'
  : value > 0 ? 'text-up' : 'text-down'
const barColor = (value: number, signed: boolean) => !signed || Math.abs(value) < 0.005 ? '#64748b'
  : value > 0 ? 'var(--color-up)' : 'var(--color-down)'

export function LiveCategoryCard({ category }: { category: CategorySummary }) {
  const { category_code: code, category_name: name, current, historical_series: history } = category
  return (
    <Link to={`/kategoriler/${code}?ay=${current.current_period}`}
      className="flex h-full min-w-0 flex-col gap-3 rounded-lg border border-border bg-surface p-4 hover:border-accent">
      <h3 className="text-sm font-semibold text-navy"><span className="num">{code}</span> · {name}</h3>
      <div className="mt-auto flex flex-wrap items-end justify-between gap-2">
        <div>
          <p className={`num text-2xl font-semibold ${tone(current.monthly_inflation)}`}>{percent(current.monthly_inflation)}</p>
          <p className="text-xs text-muted">{formatPeriod(current.previous_period)} – {formatPeriod(current.current_period)}</p>
        </div>
        <Sparkline data={history.map((row) => row.monthly_inflation)} fill={false} width={72} />
      </div>
      <p className="text-xs text-muted">Ağırlık {formatPercent(category.category_weight)} · Ortak kapsam {formatPercent(current.common_coverage)} · {formatNumber(current.comparable_item_count)} kalem</p>
      <p className="text-xs font-medium text-muted">{STATUS[current.calculation_status]}</p>
    </Link>
  )
}

type ComparisonMetric = 'monthly_inflation' | 'annual_inflation' | 'category_weight' | 'common_coverage' | 'contribution_pp'
const COMPARISON: Record<ComparisonMetric, string> = {
  monthly_inflation: 'Aylık değişim (%)', annual_inflation: 'Yıllık değişim (%)',
  category_weight: 'Sepet ağırlığı (%)', common_coverage: 'Ortak kapsam (%)',
  contribution_pp: 'Genel öncü sonuca katkı (yüzde puan)',
}

function Comparisons({ categories }: { categories: CategorySummary[] }) {
  const navigate = useNavigate()
  const [metric, setMetric] = useState<ComparisonMetric>('monthly_inflation')
  const rows = categories.map((c) => ({ code: c.category_code, name: c.category_name,
    status: c.current.calculation_status, value: metric === 'category_weight' ? c.category_weight : c.current[metric] }))
  const signed = metric !== 'common_coverage' && metric !== 'category_weight'
  const insufficient = metric === 'monthly_inflation' && categories.some((c) => c.current.calculation_status === 'insufficient_data')
  const method = categories.find((c) => c.current.contribution_method)?.current.contribution_method
  return (
    <Card className="min-w-0">
      <CardHeader title="Kategori karşılaştırması" actions={
        <label className="text-xs text-muted">Gösterge{' '}
          <select value={metric} onChange={(e) => setMetric(e.target.value as ComparisonMetric)} className="max-w-48 rounded border border-border bg-surface p-1">
            {Object.entries(COMPARISON).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select>
        </label>
      } />
      {metric === 'contribution_pp' && method === 'root_mean_square' &&
        <p className="px-4 text-xs text-muted">Bu teknik görünümde katkılar deneysel RMS hesabına aittir.</p>}
      {rows.some((r) => r.value != null) ? (
        <div className="h-[440px] p-3">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={rows} layout="vertical" margin={{ right: 24 }}>
              <CartesianGrid horizontal={false} stroke="var(--color-border)" />
              <YAxis dataKey="code" type="category" width={34} />
              <XAxis type="number" />
              <ReferenceLine x={0} stroke="#475569" />
              <Tooltip labelFormatter={(code) => {
                const row = rows.find((entry) => entry.code === code)
                return row ? `${row.name} · ${STATUS[row.status]}` : code
              }}
                formatter={(value) => [metric === 'contribution_pp' ? formatPoints(Number(value), 3) : formatPercent(Number(value)), COMPARISON[metric]]} />
              <Bar dataKey="value" isAnimationActive={false} className="cursor-pointer" onClick={(_, i) => {
                const category = categories[i]
                if (category) navigate(`/kategoriler/${category.category_code}?ay=${category.current.current_period}`)
              }}>
                {rows.map((row) => <Cell key={row.code} fill={barColor(row.value ?? 0, signed)} />)}
              </Bar>
            </BarChart>
          </ResponsiveContainer>
        </div>
      ) : <EmptyState title={insufficient ? 'Aylık oran hesaplanamadı' : 'Bu dönem için veri yok'}
        description={insufficient ? 'Fiyat gözlemleri var. Geçerli aylık bağlantı için yeterli karşılaştırılabilir ürün yok.' : 'Başka bir karşılaştırma ayı seçebilirsiniz.'} />}
    </Card>
  )
}

const HISTORICAL: Record<HistoricalMetric, string> = {
  monthly_inflation: 'Aylık değişim (%)', price_index: 'Endeks seviyesi', common_coverage: 'Ortak kapsam (%)',
}

function History({ categories, detail = false }: { categories: CategorySummary[]; detail?: boolean }) {
  const [metric, setMetric] = useState<HistoricalMetric>('monthly_inflation')
  const [codes, setCodes] = useState<string[]>(() => categories.slice(0, 3).map((c) => c.category_code))
  const selected = detail ? categories : categories.filter((c) => codes.includes(c.category_code))
  const months = categories[0]?.historical_series ?? []
  const chart = categoryChartData(months, selected, metric)
  const hasValues = selected.some((category) => category.historical_series.some((row) => row[metric] != null))
  return (
    <Card className="min-w-0">
      <CardHeader title={detail ? 'Kategori geçmişi' : 'Kategorileri zaman içinde karşılaştır'} actions={
        <label className="text-xs text-muted">Seri{' '}
          <select value={metric} onChange={(e) => setMetric(e.target.value as HistoricalMetric)} className="rounded border border-border bg-surface p-1">
            {Object.entries(HISTORICAL).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select>
        </label>
      } />
      {!detail && <fieldset className="grid gap-x-3 gap-y-2 px-4 text-xs sm:grid-cols-2 lg:grid-cols-3">
        <legend className="mb-2 text-muted">Karşılaştırılacak kategoriler</legend>
        {categories.map((c) => <label key={c.category_code} className="flex items-start gap-2">
          <input type="checkbox" checked={codes.includes(c.category_code)}
            onChange={(e) => setCodes(e.target.checked ? [...codes, c.category_code] : codes.filter((code) => code !== c.category_code))} />
          <span>{c.category_code} · {c.category_name}</span>
        </label>)}
      </fieldset>}
      {metric === 'price_index' && <p className="px-4 text-xs text-muted">
        {hasValues && detail && categories[0]?.base_period && <>Baz dönem {formatPeriod(categories[0].base_period, 'long')} = 100. </>}
        Seri, tamamlanan aylardaki geçerli ortak kategori sepeti bağlantılarıyla ilerler.
      </p>}
      {hasValues ? <div className="h-72 px-2 py-4">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={chart} margin={{ right: 18 }}>
            <CartesianGrid stroke="var(--color-border)" />
            <XAxis dataKey="month" tickFormatter={(month) => formatPeriod(month)} minTickGap={18} tick={{ fontSize: 11 }} />
            <YAxis tick={{ fontSize: 11 }} />
            {metric === 'monthly_inflation' && <ReferenceLine y={0} stroke="#475569" />}
            <Tooltip labelFormatter={(month) => formatPeriod(String(month), 'long')}
              formatter={(value, name, entry) => {
                const category = selected.find((c) => c.category_code === entry.dataKey)
                const period = category?.historical_series.find((row) => row.current_period === entry.payload?.month)
                const formatted = metric === 'price_index' ? formatNumber(Number(value), 2) : formatPercent(Number(value))
                return [formatted, period ? `${name} · ${STATUS[period.calculation_status]}` : name]
              }} />
            {selected.map((c, i) => <Line key={c.category_code} dataKey={c.category_code}
              name={c.category_name} stroke={COLORS[i % COLORS.length]} connectNulls={false} dot={{ r: 3 }} isAnimationActive={false} />)}
          </LineChart>
        </ResponsiveContainer>
      </div> : <EmptyState title="Karşılaştırılabilir seri yok"
        description={metric === 'price_index' ? 'Yayımlanan baz döneme bağlı kesintisiz kategori endeksi bulunmuyor.' : 'Bu seçime ait doğrulanmış gözlem bulunmuyor.'} />}
    </Card>
  )
}

function CategoryDetails({ code, data }: { code: string; data: CategoryDetail }) {
  const row = data.current
  const items = row.items.filter((item) => item.monthly != null)
    .sort((a, b) => (b.monthly ?? 0) - (a.monthly ?? 0))
  const missing = row.items.filter((item) => item.reason)
  const dateWindow = (window: CategoryPeriod['current_observations']) =>
    [window?.start, window?.end].map((d) => d ? formatDate(d) : '—').join(' – ')
  return (
    <>
      <Card className="p-4">
        <h2 className="text-base font-semibold text-navy">{code} · {data.category_name}</h2>
        <p className="mt-1 text-xs text-muted">{STATUS[row.calculation_status]}</p>
        <dl className="mt-4 grid grid-cols-2 gap-4 text-sm lg:grid-cols-4">
          {[
            ['Aylık değişim', percent(row.monthly_inflation)], ['Yıllık değişim', percent(row.annual_inflation)],
            ['Bazdan birikimli değişim', percent(row.cumulative_inflation)], ['Endeks seviyesi', formatNumber(row.price_index, 2)],
            ['Önceki ay kapsamı', formatPercent(row.previous_period_coverage)], ['Seçili ay kapsamı', formatPercent(row.current_period_coverage)],
            ['Ortak kapsam', formatPercent(row.common_coverage)], ['Hariç ağırlık', formatPercent(row.excluded_weight)],
            ['Gözlenen ürün serisi', formatNumber(row.observed_product_count)], ['Karşılaştırılabilir ürün serisi', formatNumber(row.comparable_product_count)],
            ['Karşılaştırılabilir kalem', formatNumber(row.comparable_item_count)], ['Hariç kalem', formatNumber(row.excluded_item_count)],
            ['TÜİK sepet ağırlığı', formatPercent(data.category_weight)],
            ['Genel öncü sonuca katkı', row.contribution_pp != null ? formatPoints(row.contribution_pp, 3) : '—'],
            ['Önceki ay gözlemleri', dateWindow(row.previous_observations)], ['Seçili ay gözlemleri', dateWindow(row.current_observations)],
            ['Son gözlem', row.last_observation_date ? formatDate(row.last_observation_date) : '—'],
            ['Hesaplama zamanı', row.last_calculated_at ? formatDateTime(row.last_calculated_at) : '—'],
          ].map(([label, value]) => <div key={label}><dt className="text-xs text-muted">{label}</dt><dd className="num font-medium text-navy">{value}</dd></div>)}
        </dl>
        {row.source_failures.length > 0 && <p className="mt-3 text-xs text-muted">Sorgu hatası bulunan kaynak grupları {row.source_failures.join(', ')}.</p>}
        {row.annual_inflation == null && <p className="mt-3 text-xs text-muted">Yıllık değişim için 12 aylık kesintisiz endeks bağlantısı gerekiyor.</p>}
        {row.contribution_method === 'root_mean_square' && <p className="mt-2 text-xs text-muted">Bu tarihsel katkı kaydı deneysel RMS göstergesine aittir. Kategori aylık değişimi Jevons ile hesaplanır.</p>}
      </Card>
      <History key={code} categories={[data]} detail />
      {row.subcategories.length > 0 && <Card className="p-4">
        <h3 className="font-semibold text-navy">Alt gruplar</h3>
        <ul className="mt-2 divide-y divide-border text-sm">
          {row.subcategories.map((sub) => <li key={sub.code} className="py-2">
            <Link className="text-accent" to={explorerUrl(sub.code, row.current_period)}>{sub.code} · {sub.name ?? 'Alt grup'}</Link>
            {' · '}{percent(sub.monthly)}{' · Sepet ağırlığı '}{formatPercent(sub.weight)}
          </li>)}
        </ul>
      </Card>}
      {items.length > 0 && <div className="grid gap-4 sm:grid-cols-2">
        {[{ title: 'En yüksek değişimler', entries: items.slice(0, 5) },
          { title: 'En düşük değişimler', entries: items.slice(-5).reverse() }].map(({ title, entries }) => (
          <Card className="p-4" key={title}>
            <h3 className="font-semibold text-navy">{title}</h3>
            <ul className="mt-2 divide-y divide-border text-sm">
              {entries.map((item) => <li key={item.code} className="py-2">{item.name} · <span className={tone(item.monthly)}>{percent(item.monthly)}</span></li>)}
            </ul>
          </Card>
        ))}
      </div>}
      {missing.length > 0 && <Card className="p-4">
        <details><summary className="cursor-pointer font-semibold text-navy">Hesaba girmeyen kalemler ({missing.length})</summary>
          <ul className="mt-2 divide-y divide-border text-sm">
            {missing.map((item) => <li key={item.code} className="py-2">{item.code} · {item.name} · {formatPercent(item.weight)} · {REASONS[item.reason ?? ''] ?? item.reason}</li>)}
          </ul>
        </details>
      </Card>}
    </>
  )
}

function CategoryWindow({ code, range, initialMonth }: { code?: string; range: DateRange; initialMonth?: string }) {
  const { previewPage } = useDateRange()
  const [month, setMonth] = useState(initialMonth && initialMonth >= range.start && initialMonth <= range.end ? initialMonth : undefined)
  const [sort, setSort] = useState('code')
  const { data: result, error, mutate } = useSWR(
    ['technical-category', range.start, range.end, range.preset, code, code ? month : undefined], async () => {
      const load = async (observe?: (headers: Headers) => void) => {
        const summaries = await getCategorySummaries(range, undefined, observe)
        const detail = code && summaries.length
          ? await getCategoryDetail(code, range, month ?? summaries[0].current.current_period, observe) : null
        return { summaries, detail }
      }
      if (!previewPage) return { data: await load(), stamp: undefined as PublicationStamp | undefined, stale: false }
      return fencedPublication({ start: addMonths(range.start, -previewPeriodMonths(range.preset)), end: range.end }, load)
    }, { shouldRetryOnError: false })
  const data = result?.data.summaries
  const state = categoryPanelState(data, error)
  if (state === 'error') return <Card><ErrorState error={error} onRetry={() => mutate()} /></Card>
  if (!data) return <div className="grid gap-3 sm:grid-cols-3">{Array.from({ length: 6 }, (_, i) => <Skeleton key={i} className="h-36" />)}</div>
  if (state === 'empty') return <EmptyState title="Kategori listesi bulunamadı" />
  const selected = month ?? data[0].current.current_period
  const selectedCategories = data.map((category) => ({
    ...category,
    current: category.historical_series.find((row) => row.current_period === selected) ?? category.current,
  }))
  const sorted = [...selectedCategories].sort((a, b) => {
    if (sort === 'name') return a.category_name.localeCompare(b.category_name, 'tr')
    if (sort === 'code') return a.category_code.localeCompare(b.category_code)
    if (sort === 'weight') return b.category_weight - a.category_weight
    const metric = sort === 'contribution_pp' || sort === 'annual_inflation' ? sort : 'monthly_inflation'
    return (b.current[metric] ?? -Infinity) - (a.current[metric] ?? -Infinity)
  })
  return (
    <>
      <PublicationStale stale={result?.stale ?? false} />
      <label className="flex flex-wrap items-center gap-2 text-sm text-muted">Karşılaştırma ayı
        <select className="rounded border border-border bg-surface p-2 text-navy" value={selected} onChange={(e) => setMonth(e.target.value)}>
          {data[0].historical_series.slice().reverse().map((row) =>
            <option key={row.current_period} value={row.current_period}>{formatPeriod(row.current_period, 'long')}</option>)}
        </select>
      </label>
      {code ? <>
        {result?.stamp && <PeriodInflation range={{ ...range, end: selected }} series={code} stamp={result.stamp}
          refresh={() => void mutate()} />}
        {result?.data.detail && <CategoryDetails code={code} data={result.data.detail} />}
      </> : <>
        <label className="flex flex-wrap items-center gap-2 text-sm text-muted">Kartları sırala
          <select className="rounded border border-border bg-surface p-2 text-navy" value={sort} onChange={(e) => setSort(e.target.value)}>
            <option value="code">COICOP kodu</option><option value="name">Kategori adı</option><option value="weight">Sepet ağırlığı</option>
            <option value="monthly_inflation">Aylık değişim</option><option value="annual_inflation">Yıllık değişim</option>
            <option value="contribution_pp">Genel sonuca katkı</option>
          </select>
        </label>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {sorted.map((category) => <LiveCategoryCard key={category.category_code} category={category} />)}
        </div>
        <Comparisons categories={selectedCategories} />
        <History categories={data} />
      </>}
    </>
  )
}

export function CategoryInflationPage({ code, month }: { code?: string; month?: string }) {
  const { range, metaError, retryMeta, previewUnavailable } = useDateRange()
  return <div className="flex flex-col gap-5">
    <PageIntro title="Kategori Analizi" description="13 COICOP grubunda aylık fiyat değişimi, harcama ağırlığı ve karşılaştırılabilir veri kapsamı." />
    {code && <Link to="/kategoriler" className="text-sm text-accent">Tüm ana gruplara dön</Link>}
    {metaError ? <Card><ErrorState error={metaError} onRetry={retryMeta} /></Card>
      : previewUnavailable ? <Card className="p-5">Henüz doğrulanmış öncü kategori çıktısı yok.</Card>
      : range ? <CategoryWindow key={`${code}:${range.start}:${range.end}:${month}`} code={code} range={range} initialMonth={month} />
      : <Skeleton className="h-72" />}
  </div>
}


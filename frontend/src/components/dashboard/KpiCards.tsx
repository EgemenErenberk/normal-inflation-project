import { Activity, CalendarRange, Package, TrendingUp, type LucideIcon } from 'lucide-react'
import { useState } from 'react'
import useSWR from 'swr'
import type { DateRange, KpiMetric } from '@/types'
import { formatNumber, formatPercent, formatPeriod, formatSignedPercent } from '@/lib/format'
import { isUsingMockData } from '@/services'
import { getPreliminaryInflation, type PreliminaryComparison } from '@/services/preliminaryInflation'
import { useSummary } from '@/hooks/useInflationData'
import { useDateRange } from '@/context/DateRangeContext'
import { Card } from '@/components/ui/Card'
import { ChangeBadge, changeTone } from '@/components/ui/ChangeBadge'
import { DemoBadge } from '@/components/ui/Controls'
import { Sparkline } from '@/components/ui/Sparkline'
import { ErrorState, Skeleton } from '@/components/ui/States'
import { CoverageDetails, PreliminaryCoverageDetails } from './CoverageDetails'

const ICONS: Record<KpiMetric['id'], LucideIcon> = {
  cumulative: TrendingUp,
  monthly: CalendarRange,
  annual: Activity,
  'tracked-products': Package,
  index: TrendingUp,
}

const TONE_COLORS = {
  negative: 'var(--color-up)',
  positive: 'var(--color-down)',
  neutral: 'var(--color-navy)',
}

function KpiCard({ metric, demo }: { metric: KpiMetric; demo: boolean }) {
  const Icon = ICONS[metric.id]
  const tone = metric.change === null ? 'neutral' : changeTone(metric.change, metric.higherIsWorse)
  const value = metric.unit === 'percent'
    ? metric.id === 'monthly' && metric.value != null ? formatSignedPercent(metric.value) : formatPercent(metric.value)
    : formatNumber(metric.value, metric.id === 'index' ? 2 : 0)

  return (
    <Card className="flex flex-col gap-4 p-5">
      <div className="flex items-start justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="flex size-7 items-center justify-center rounded-md bg-surface-muted text-navy ring-1 ring-border">
            <Icon className="size-3.5" aria-hidden="true" />
          </span>
          <h3 className="text-xs font-medium text-muted">{metric.label}</h3>
        </div>
        {demo && <DemoBadge />}
      </div>

      <div className="flex items-end justify-between gap-3">
        <div className="min-w-0">
          <p className="num text-2xl font-semibold text-navy sm:text-[28px]">{value}</p>
          <div className="mt-2 flex flex-wrap items-center gap-1.5">
            {metric.change !== null && (
              <ChangeBadge value={metric.change} unit={metric.changeUnit} higherIsWorse={metric.higherIsWorse} />
            )}
            <span className="text-[11px] text-subtle">{metric.comparisonLabel}</span>
          </div>
        </div>
        <Sparkline data={metric.trend} color={TONE_COLORS[tone]} className="shrink-0" />
      </div>
    </Card>
  )
}

function comparisonLabel({ previous, current, common_coverage_pct, common_items }: PreliminaryComparison) {
  const sameYear = previous.slice(0, 4) === current.slice(0, 4)
  const start = formatPeriod(previous, 'long')
  return `${sameYear ? start.replace(/\s\d{4}$/, '') : start}–${formatPeriod(current, 'long')} · Ortak TÜİK kapsamı ${formatPercent(common_coverage_pct)} · ${formatNumber(common_items)} kalem`
}

function RangeKpiCards({ range }: { range: DateRange }) {
  const [month, setMonth] = useState<string>()
  const prelim = useSWR(isUsingMockData ? null : ['preliminary-inflation', range.start, range.end],
    () => getPreliminaryInflation(range), { shouldRetryOnError: false })
  const endSummary = useSummary()
  const fullMonthly = endSummary.data?.metrics.find((metric) => metric.id === 'monthly')?.value
  const months = prelim.data?.slice().reverse() ?? []
  const selection = month ?? (fullMonthly == null ? months.find((row) => row.status === 'provisional')?.current : undefined) ?? range.end
  const summary = useSummary(selection === range.end ? undefined : selection)
  const { data, error, isLoading, mutate } = summary
  const comparison = !prelim.error ? months.find((row) => row.current === selection) : undefined
  const valid = comparison?.status === 'provisional' ? comparison : undefined
  const metrics = data?.metrics.map((metric): KpiMetric => {
    if (metric.id === 'monthly' && metric.value == null) {
      if (valid?.monthly_pct != null) return { ...metric, label: 'Öncü aylık değişim', value: valid.monthly_pct,
        comparisonLabel: `${comparisonLabel(valid)}${valid.method === 'root_mean_square' ? ' · Kareli ortalama' : ''} · Geçici sonuç.`, trend: [], change: null }
      if (comparison?.status === 'partial_window') return { ...metric, comparisonLabel: 'Kaynak sorguları veya ayın veri penceresi eksik.' }
    }
    if (metric.id === 'tracked-products' && valid?.tracked_product_series != null) return {
      ...metric, value: valid.tracked_product_series, comparisonLabel: 'Ortak sepet hesabına giren benzersiz ürün serileri.',
    }
    return metric
  })

  return (
    <section aria-labelledby="kpi-heading" className="flex flex-col gap-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="kpi-heading" className="text-sm font-semibold text-navy">
          Temel Göstergeler
        </h2>
        {data && range && (
          <p className="text-xs text-muted">
            {data.asOf && <>Referans dönem: <span className="font-medium text-ink">{formatPeriod(data.asOf, 'long')}</span>{' · '}</>}
            Aralık: <span className="num">{formatPeriod(range.start)} – {formatPeriod(range.end)}</span>
          </p>
        )}
        {months.length > 0 && (
          <label className="flex flex-wrap items-center gap-2 text-xs text-muted">
            Karşılaştırma ayı
            <select className="rounded-md border border-border bg-surface px-2 py-1.5" value={selection}
              onChange={(event) => setMonth(event.target.value)}>
              {months.map((row) => <option key={row.current} value={row.current}>{formatPeriod(row.current, 'long')}</option>)}
            </select>
          </label>
        )}
      </div>

      {error ? (
        <Card>
          <ErrorState error={error} onRetry={() => mutate()} />
        </Card>
      ) : (
        <div className={`grid gap-4 sm:grid-cols-2 ${data?.isDemo ? 'xl:grid-cols-4' : 'lg:grid-cols-3 xl:grid-cols-5'}`}>
          {isLoading || !data
            ? Array.from({ length: 4 }, (_, i) => (
                <Card key={i} className="flex flex-col gap-4 p-5">
                  <Skeleton className="h-4 w-32" />
                  <Skeleton className="h-8 w-28" />
                  <Skeleton className="h-4 w-40" />
                </Card>
              ))
            : metrics?.map((m) => <KpiCard key={m.id} metric={m} demo={data.isDemo} />)}
        </div>
      )}
      {data?.coverage && <CoverageDetails coverage={data.coverage} />}
      {comparison && comparison.status !== 'unavailable' && <PreliminaryCoverageDetails comparison={comparison} />}
      {prelim.error && <ErrorState error={prelim.error} onRetry={() => void prelim.mutate()} />}
    </section>
  )
}

export function KpiCards() {
  const { range } = useDateRange()
  return range ? <RangeKpiCards key={`${range.start}:${range.end}`} range={range} /> : null
}

import { useState } from 'react'
import { Link } from 'react-router-dom'
import useSWR from 'swr'
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { CHART_COLORS, ChartTooltip, axisTickStyle } from '@/components/charts/ChartTooltip'
import { ErrorState, LoadingState } from '@/components/ui/States'
import { ApiError } from '@/services/apiClient'
import { addMonths } from '@/lib/utils'
import { formatDate, formatPercent, formatPeriod, formatPoints, formatSignedPercent } from '@/lib/format'
import { explorerApi, type ExplorerNode } from '@/services/explorerApi'
import { contributionReasons, explorerUrl, matchesRevision, publicationLabel } from '@/services/explorerPresentation'
import { ExplorerResults, ExplorerStale, Metric } from './ExplorerResults'

export function ExplorerDetail({ period, digest, code, query, refresh, division = false }: {
  period: string; digest: string | null; code: string; query: string; refresh: () => void; division?: boolean
}) {
  const detail = useSWR(['explorer-node', period, digest, code], () => explorerApi.node(period, code),
    { shouldRetryOnError: (error: unknown) => !(error instanceof ApiError && error.status === 404) })
  if (detail.error) return detail.error instanceof ApiError && detail.error.status === 404
    ? <section className="space-y-3 rounded-xl border border-border bg-surface p-5">
      <h2 className="text-lg font-semibold">Bu COICOP kodu bulunamadı</h2>
      <Link to={explorerUrl(undefined, period, query)} className="footer-link text-sm">Keşfe dön</Link>
    </section>
    : <ErrorState error={detail.error} onRetry={() => void detail.mutate()} />
  if (!detail.data) return <LoadingState />
  const { node, children } = detail.data.data
  if (!matchesRevision([node, ...children], period, digest)) return <ErrorState
    error={new Error('Seçili yayının revizyonu değişti. Sonuçları yenileyin.')}
    onRetry={() => { refresh(); void detail.mutate() }} />
  return <div className="space-y-6">
    <ExplorerStale stale={detail.data.stale} />
    <nav aria-label="COICOP konumu">
      <ol className="flex flex-wrap items-baseline gap-x-2 gap-y-1 text-xs text-muted">
        <li><Link className="footer-link" to={division ? `/kategoriler?ay=${period}` : explorerUrl(undefined, period, query)}>
          {division ? 'Kategori analizi' : query ? 'Arama sonuçları' : 'Ana kategoriler'}
        </Link></li>
        {node.breadcrumbs.map((step) => <li key={step.code} className="min-w-0 break-words">
          <span className="mr-2" aria-hidden="true">/</span>
          {step.code === node.code ? <span aria-current="page">{step.name_tr}</span>
            : <Link className="footer-link" to={explorerUrl(step.code, period, query)}>{step.name_tr}</Link>}
        </li>)}
      </ol>
    </nav>
    <section className="overflow-hidden rounded-xl border border-border bg-surface">
      <div className="bg-surface-muted px-5 py-5 sm:px-7">
        <h2 className="max-w-4xl break-words text-2xl font-semibold tracking-tight sm:text-3xl">{node.name_tr}</h2>
        <p className="mt-2 text-sm text-muted">{node.name_en} · COICOP {node.code}</p>
        <p className="mt-2 text-sm text-muted">
          {formatPeriod(period, 'long')} · {publicationLabel(node)}
          {node.observation_cutoff && <> · Veri kesimi {formatDate(node.observation_cutoff)}</>}
        </p>
      </div>
      <div className="space-y-5 px-5 py-5 sm:px-7">
        <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3">
          <Metric label="Aylık fiyat değişimi" formatted={formatSignedPercent(node.monthly_inflation_pct)} />
          <Metric label="Genel enflasyona katkı" formatted={formatPoints(node.contribution_pp, 3)} />
          <Metric label="Ağırlık kapsamı" formatted={formatPercent(node.coverage_pct)} />
        </dl>
        <div className="space-y-2 text-sm text-muted">
          {node.monthly_inflation_pct === null && <p>Bu ay için karşılaştırılabilir aylık fiyat değişimi bulunmuyor.</p>}
          {node.rate_basis === 'published_category_items' && <p>
            Aylık değişim, kategori sepetindeki geçerli kalemlere dayanır. Genel sepet katkısı ayrı doğrulanır.
          </p>}
          {node.contribution_pp === null && <p>
            {contributionReasons[node.contribution_unavailable_reason ?? ''] ?? 'Bu ay için doğrulanmış katkı yok.'}
          </p>}
          <p>Katkı, bu başlığın genel Jevons sonucunu kaç yüzde puan değiştirdiğini gösterir. Fiyat değişimine ve başlığın sepet ağırlığına bağlıdır.</p>
          {!node.has_children && <p>Kalem enflasyonu, karşılaştırılabilen fiyat gözlemlerini birleştirir. Tek tek ürünlerin veya mağazaların fiyatı farklı değişebilir.</p>}
          {node.weight_status === 'previous_year_preview' && <p className="text-warn">
            Geçici tahmin · {node.weight_year ?? 'Önceki yıl'} ağırlıkları kullanılmıştır.
          </p>}
          {node.provisional_ingestion_recoveries.length > 0 && <p className="text-warn">
            Veri kurtarma kapsamı bağımsız olarak doğrulanmadı.{' '}
            {node.provisional_ingestion_recoveries.map((run) =>
              `${run.schema_name} ${run.failed_run_id} → ${run.recovery_run_id}`).join(' · ')}
          </p>}
        </div>
        <Weights node={node} />
      </div>
    </section>
    {node.has_children && children.length > 0 && <section className="space-y-3">
      <h3 className="text-xl font-semibold tracking-tight">Alt başlıklar</h3>
      {division ? <ul className="divide-y divide-border rounded-xl border border-border bg-surface">
        {children.map((child) => <li key={child.code}>
          <Link className="flex flex-wrap justify-between gap-2 px-4 py-3 text-sm hover:bg-surface-muted"
            to={explorerUrl(child.code, period)}>
            <span className="min-w-0 font-medium text-accent">{child.name_tr}</span>
            <span className="num text-muted">{formatSignedPercent(child.monthly_inflation_pct)}
              {child.rate_basis === 'published_category_items' && ' · Kategori sepeti'}
            </span>
          </Link>
        </li>)}
      </ul> : <ExplorerResults key={`${code}:${period}`} rows={children} period={period} query={query}
        scope={`${node.name_tr} · doğrudan alt başlıklar`} stale={detail.data.stale} />}
    </section>}
    <ExplorerHistory key={`${code}:${period}`} node={node} refresh={refresh} />
  </div>
}

function Weights({ node }: { node: ExplorerNode }) {
  return <details className="rounded-control border border-border px-4 py-2 text-sm">
    <summary className="min-h-8 cursor-pointer py-1 font-semibold text-accent">Sepet ağırlıklarını incele</summary>
    <dl className="grid grid-cols-2 gap-3 pt-2 lg:grid-cols-4">
      <Metric label="Resmî referans ağırlığı" formatted={formatPercent(node.official_weight_pct, 4)} />
      <Metric label="Dağıtılmış sepet ağırlığı" formatted={formatPercent(node.allocated_basket_weight_pct, 4)} />
      <Metric label="Kapsanan sepet ağırlığı" formatted={formatPercent(node.covered_weight_pct, 4)} />
      <Metric label="Normalize katkı ağırlığı" formatted={formatPercent(node.normalized_contribution_weight_pct, 4)} />
    </dl>
    <p className="mt-3 text-xs leading-relaxed text-muted">
      Dağıtılmış ağırlık, tam sepette bu başlığa ayrılan paydır. Yedi haneli kalemlerin bu payı ayrı yayımlanmış resmî ağırlık değildir.
      Kapsanan ağırlık karşılaştırılabilen kısmı gösterir. Normalize ağırlık, kapsanan payın karşılaştırılabilir genel sepet içindeki oranıdır.
    </p>
  </details>
}

function ExplorerHistory({ node, refresh }: { node: ExplorerNode; refresh: () => void }) {
  const [months, setMonths] = useState(6)
  const end = node.period
  const start = addMonths(end, 1 - months)
  const history = useSWR(['explorer-history', node.code, start, end, node.revision_digest],
    () => explorerApi.history(node.code, start, end))
  const rows = history.data?.data
  const matching = rows?.find((row) => row.period === end)?.revision_digest === node.revision_digest
  return <section className="min-w-0 rounded-xl border border-border bg-surface p-5 sm:p-7" aria-labelledby="explorer-history">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h3 id="explorer-history" className="text-xl font-semibold tracking-tight">Aylık geçmiş</h3>
      <label className="flex items-center gap-2 text-xs text-muted">Geçmiş aralığı
        <select className="ui-field" value={months} onChange={(event) => setMonths(Number(event.target.value))}>
          {[6, 12, 24, 36].map((count) => <option key={count} value={count}>{count} ay</option>)}
        </select>
      </label>
    </div>
    {history.error ? <ErrorState error={history.error} onRetry={() => void history.mutate()} />
      : !rows ? <LoadingState />
        : !matching ? <ErrorState error={new Error('Geçmiş ile seçili yayın farklı revizyonlara ait.')}
          onRetry={() => { refresh(); void history.mutate() }} />
          : <div className="mt-4 space-y-3">
            <ExplorerStale stale={history.data?.stale ?? false} />
            {rows.some((row) => row.monthly_inflation_pct !== null) ?
              <div className="h-56 min-w-0 sm:h-64">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={rows} margin={{ top: 8, right: 14, bottom: 8, left: 0 }}>
                    <CartesianGrid vertical={false} stroke={CHART_COLORS.grid} />
                    <XAxis dataKey="period" tickFormatter={(period: string) => formatPeriod(period)}
                      tick={axisTickStyle} minTickGap={24} tickMargin={8} />
                    <YAxis tickFormatter={(value: number) => formatPercent(value, 1)} width={62} tick={axisTickStyle} />
                    <Tooltip filterNull={false} content={({ active, label }) => {
                      const row = rows.find((entry) => entry.period === label)
                      return row ? <ChartTooltip active={active} title={formatPeriod(row.period, 'long')}
                        rows={[
                          { label: 'Aylık değişim', value: formatSignedPercent(row.monthly_inflation_pct), color: CHART_COLORS.navy },
                          { label: 'Katkı', value: formatPoints(row.contribution_pp, 3), color: CHART_COLORS.accent },
                        ]} footer={publicationLabel(row)} /> : null
                    }} />
                    <Bar name="Aylık fiyat değişimi" dataKey="monthly_inflation_pct" fill={CHART_COLORS.accent}
                      minPointSize={(value) => value === 0 ? 2 : 0} maxBarSize={28} isAnimationActive={false} />
                  </BarChart>
                </ResponsiveContainer>
              </div> : <p className="text-sm text-muted">Seçili aralıkta aylık fiyat değişimi yayımlanmamış.</p>}
            <details>
              <summary className="min-h-8 cursor-pointer py-1 text-sm font-medium text-accent">Aylık değerler ve katkılar</summary>
              <ul className="divide-y divide-border border-t border-border">
                {rows.map((row) => <li key={row.period} className="grid grid-cols-2 gap-2 py-2 sm:grid-cols-3">
                  <div className="col-span-2 text-sm font-medium sm:col-span-1">{formatPeriod(row.period)}
                    <span className="block text-xs font-normal text-muted">{publicationLabel(row)}</span>
                    {row.rate_basis === 'published_category_items' && <span className="text-xs text-muted">Kategori sepeti</span>}
                  </div>
                  <dl className="col-span-2 grid grid-cols-2 gap-2">
                    <Metric label="Aylık değişim" formatted={formatSignedPercent(row.monthly_inflation_pct)} />
                    <Metric label="Katkı" formatted={formatPoints(row.contribution_pp, 3)} />
                  </dl>
                </li>)}
              </ul>
            </details>
          </div>}
  </section>
}

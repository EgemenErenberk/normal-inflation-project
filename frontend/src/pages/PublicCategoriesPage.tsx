import { useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowRight } from 'lucide-react'
import useSWR from 'swr'
import { ExplorerDetail } from '@/components/explorer/ExplorerDetail'
import { ExplorerStale, Metric } from '@/components/explorer/ExplorerResults'
import { PublicationHeader, PublicationState } from '@/components/research/PublicationHeader'
import { ErrorState, LoadingState } from '@/components/ui/States'
import { usePublicationMonth } from '@/hooks/usePublicationMonth'
import { formatPercent, formatPoints, formatSignedPercent } from '@/lib/format'
import { divisionComparison, type DivisionMetric } from '@/services/divisionPresentation'
import { explorerApi } from '@/services/explorerApi'
import { explorerUrl, matchesRevision } from '@/services/explorerPresentation'

export function PublicCategoriesPage({ code }: { code?: string }) {
  const selection = usePublicationMonth()
  const { period, selected } = selection
  const techHref = `/kategoriler${code ? '/' + code : ''}?gorunum=teknik${period ? '&ay=' + period : ''}`
  return <div className="space-y-6">
    <PublicationHeader title="Kategori analizi"
      description={code ? 'Ana harcama grubunun aylık değişimini, katkısını ve alt gruplarını inceleyin.'
        : 'Ana harcama gruplarını fiyat değişimi, genel enflasyona katkı ve kapsanan ağırlığa göre karşılaştırın.'}
      selection={selection} />
    <PublicationState selection={selection}>
      {selected && (code ? <ExplorerDetail key={code} code={code} period={period} digest={selected.revision.digest}
        query="" refresh={() => void selection.revision.mutate()} division />
        : <DivisionOverview period={period} digest={selected.revision.digest} refresh={() => void selection.revision.mutate()} />)}
    </PublicationState>
    <div className="flex flex-wrap gap-x-5 gap-y-2 border-t border-border pt-4 text-sm">
      <Link to={explorerUrl(code, period)} className="footer-link">{code ? 'Bu grubu Keşfet’te incele' : 'Alt grupları ve kalemleri keşfet'}</Link>
      <Link to={techHref} className="footer-link">Teknik kategori görünümü</Link>
    </div>
  </div>
}

const metrics: { value: DivisionMetric; label: string }[] = [
  { value: 'monthly_inflation_pct', label: 'Aylık değişim (%)' },
  { value: 'contribution_pp', label: 'Katkı (yüzde puan)' },
  { value: 'coverage_pct', label: 'Ağırlık kapsamı (%)' },
]

function DivisionOverview({ period, digest, refresh }: { period: string; digest: string; refresh: () => void }) {
  const [metric, setMetric] = useState<DivisionMetric>('monthly_inflation_pct')
  const query = useSWR(['explorer-results', period, digest, ''], () => explorerApi.roots(period))
  const rows = query.data?.data
  if (query.error) return <ErrorState error={query.error} onRetry={() => void query.mutate()} />
  if (!rows) return <LoadingState />
  if (!matchesRevision(rows, period, digest)) return <ErrorState
    error={new Error('Kategori sonuçları seçili yayınla eşleşmiyor.')}
    onRetry={() => { refresh(); void query.mutate() }} />
  const data = divisionComparison(rows, metric)
  const label = metrics.find((entry) => entry.value === metric)?.label
  return <section className="space-y-4" aria-labelledby="division-comparison">
    <ExplorerStale stale={query.data?.stale ?? false} />
    <div className="flex flex-wrap items-end justify-between gap-3">
      <div>
        <h2 id="division-comparison" className="text-2xl font-semibold tracking-tight">Ana grupların karşılaştırması</h2>
        <p className="mt-1 text-sm text-muted">{rows.length} ana grup · {label} büyükten küçüğe sıralanır.</p>
      </div>
      <label className="flex flex-col gap-1 text-xs text-muted">Karşılaştırma ölçütü
        <select className="ui-field" value={metric}
          onChange={(event) => setMetric(event.target.value as DivisionMetric)}>
          {metrics.map((entry) => <option value={entry.value} key={entry.value}>{entry.label}</option>)}
        </select>
      </label>
    </div>
    <p className="text-sm text-muted">
      Orta çizgi sıfırı gösterir. Katkı sıralaması harcama ağırlığını da hesaba katar. Çizgi (—), ölçüm bulunmadığını gösterir.
    </p>
    <ol aria-label={label} className="overflow-hidden rounded-xl border border-border bg-surface divide-y divide-border">
      {data.map(({ row, value, width }) => <li key={row.code}>
        <Link to={`/kategoriler/${row.code}?ay=${period}`}
          className="grid min-w-0 gap-3 px-4 py-3 hover:bg-surface-muted focus-visible:-outline-offset-2 sm:px-5 lg:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)_minmax(0,1.15fr)] lg:items-center">
          <div className="flex min-w-0 items-start justify-between gap-2">
            <div>
              <p className="text-sm font-semibold break-words">{row.name_tr}</p>
              <p className="mt-0.5 text-xs text-muted">COICOP {row.code}
                {row.rate_basis === 'published_category_items' && ' · Kategori sepeti'}
              </p>
            </div>
            <ArrowRight className="shrink-0 text-accent lg:hidden" size={16} aria-hidden="true" />
          </div>
          <div className="flex min-w-0 items-center gap-2 lg:px-3">
            <div className="relative h-4 min-w-0 flex-1 rounded-sm bg-surface-muted" aria-hidden="true">
              <span className="absolute top-0 bottom-0 left-1/2 w-px bg-border-strong" />
              {value !== null && <span
                className={`absolute top-1 h-2 rounded-sm ${value < 0 ? 'bg-down' : value > 0 ? 'bg-up' : 'bg-navy'}`}
                style={{ left: `${value < 0 ? 50 - width : 50}%`, width: value === 0 ? '3px' : `${width}%` }} />}
            </div>
          </div>
          <dl className="grid grid-cols-3 gap-2">
            <Metric label="Aylık değişim" formatted={formatSignedPercent(row.monthly_inflation_pct)} />
            <Metric label="Katkı" formatted={formatPoints(row.contribution_pp, 3)} />
            <Metric label="Kapsam" formatted={formatPercent(row.coverage_pct)} />
          </dl>
        </Link>
      </li>)}
    </ol>
  </section>
}

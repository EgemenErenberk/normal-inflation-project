import { useState } from 'react'
import { ArrowUpRight, Download } from 'lucide-react'
import { Link } from 'react-router-dom'
import { formatPercent, formatPoints, formatSignedPercent } from '@/lib/format'
import type { ExplorerNode } from '@/services/explorerApi'
import {
  explorerCsv, explorerUrl, visibleExplorerRows,
  type AvailabilityFilter, type ExplorerSort,
} from '@/services/explorerPresentation'

const sortOptions: { value: ExplorerSort; label: string }[] = [
  { value: 'source', label: 'Sonuç sırası' },
  { value: 'name', label: 'Ada göre' },
  { value: 'monthly_inflation_pct', label: 'Aylık değişim · azalan' },
  { value: 'contribution_pp', label: 'Katkı · azalan' },
  { value: 'coverage_pct', label: 'Kapsam · azalan' },
]
const availabilityOptions: { value: AvailabilityFilter; label: string }[] = [
  { value: 'all', label: 'Tümü' },
  { value: 'available', label: 'Aylık değişim var' },
  { value: 'unavailable', label: 'Aylık değişim yok' },
]

export function ExplorerStale({ stale }: { stale: boolean }) {
  return stale && <p role="status" className="ui-status bg-warn-soft text-warn">
    Güncel geçmiş okunamadı. Son erişilebilir yayın gösteriliyor.
  </p>
}

export function ExplorerResults({ rows, period, query, scope, stale }: {
  rows: ExplorerNode[]
  period: string
  query?: string
  scope: string
  stale: boolean
}) {
  const [sort, setSort] = useState<ExplorerSort>('source')
  const [availability, setAvailability] = useState<AvailabilityFilter>('all')
  const visible = visibleExplorerRows(rows, sort, availability)

  function download() {
    const url = URL.createObjectURL(new Blob([explorerCsv(visible, scope, stale)], { type: 'text/csv;charset=utf-8' }))
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = `coicop-${period}.csv`
    anchor.click()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  }

  return <div className="space-y-3">
    <div className="flex flex-wrap items-end justify-between gap-3">
      <div className="flex min-w-0 flex-wrap gap-3">
        <label className="flex flex-col gap-1 text-xs text-muted">Sırala
          <select className="ui-field" value={sort} onChange={(event) => setSort(event.target.value as ExplorerSort)}>
            {sortOptions.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-xs text-muted">Veri durumu
          <select className="ui-field" value={availability}
            onChange={(event) => setAvailability(event.target.value as AvailabilityFilter)}>
            {availabilityOptions.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
          </select>
        </label>
      </div>
      <button type="button" className="ui-button gap-2" disabled={!visible.length} onClick={download}>
        <Download size={16} aria-hidden="true" /> Görünen sonuçları CSV indir
      </button>
    </div>
    <p className="text-sm text-muted" role="status">{visible.length} / {rows.length} sonuç · {scope}</p>
    {visible.length === 0 ? <p className="rounded-control border border-border p-4 text-sm text-muted">
      Bu filtreye uyan sonuç bulunamadı.
    </p> : <div className="overflow-hidden rounded-xl border border-border bg-surface">
      <div aria-hidden="true" className="hidden grid-cols-[minmax(0,1.35fr)_minmax(0,1fr)] gap-3 border-b border-border bg-surface-muted px-4 py-2 text-xs font-medium text-muted md:grid">
        <span>Tüketim kalemi veya kategori</span>
        <div className="grid grid-cols-3 gap-2"><span>Aylık değişim</span><span>Katkı</span><span>Kapsam</span></div>
      </div>
      <ul className="divide-y divide-border">
      {visible.map((row) => <li key={row.code}>
        <Link to={explorerUrl(row.code, period, query)}
          className="grid min-w-0 gap-3 px-4 py-3 hover:bg-surface-muted focus-visible:-outline-offset-2 md:grid-cols-[minmax(0,1.35fr)_minmax(0,1fr)] md:items-center">
          <div className="min-w-0">
            <p className="flex items-start justify-between gap-2 text-sm font-semibold">
              <span className="break-words">{row.name_tr}</span>
              <ArrowUpRight className="shrink-0 text-accent md:hidden" size={16} aria-hidden="true" />
            </p>
            <p className="mt-1 text-xs text-muted">
              <span className="num">COICOP {row.code}</span>
              {row.availability === 'unavailable' ? ' · Aylık değişim yok'
                : row.rate_basis === 'published_category_items' ? ' · Kategori sepeti' : ''}
            </p>
          </div>
          <dl className="grid min-w-0 grid-cols-3 gap-2">
            <Metric label="Aylık değişim" formatted={formatSignedPercent(row.monthly_inflation_pct)} compactLabel />
            <Metric label="Katkı" formatted={formatPoints(row.contribution_pp, 3)} compactLabel />
            <Metric label="Kapsam" formatted={formatPercent(row.coverage_pct)} compactLabel />
          </dl>
        </Link>
      </li>)}
      </ul>
    </div>}
  </div>
}

export function Metric({ label, formatted, compactLabel = false }: {
  label: string; formatted: string; compactLabel?: boolean
}) {
  const color = formatted.startsWith('+') ? 'text-up' : formatted.startsWith('−') ? 'text-down' : 'text-navy'
  return <div className="min-w-0">
    <dt className={`text-xs text-muted ${compactLabel ? 'md:sr-only' : ''}`}>{label}</dt>
    <dd className={`num mt-0.5 break-words text-sm font-semibold ${color}`}>{formatted}</dd>
  </div>
}

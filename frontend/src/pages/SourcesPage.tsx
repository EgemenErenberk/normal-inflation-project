import { useMemo, useState } from 'react'
import {
  Armchair, CarFront, ChevronDown, Database, Gamepad2, GraduationCap, HeartPulse, House,
  Package, Search, Shield, Shirt, ShoppingBasket, Utensils, Wifi, Wine,
} from 'lucide-react'
import useSWR from 'swr'
import type { DataSource, SourceStatus } from '@/types'
import type { SortState } from '@/hooks/useSortable'
import { formatNumber, formatPercent, formatPeriod } from '@/lib/format'
import { useDateRange } from '@/context/DateRangeContext'
import { cn } from '@/lib/utils'
import { Card } from '@/components/ui/Card'
import { EmptyState, ErrorState, Skeleton } from '@/components/ui/States'
import { SortableHeader, tableHeadClass, tableRowClass } from '@/components/ui/Table'
import { PageIntro } from '@/components/layout/PageIntro'
import { httpApi } from '@/services/httpApi'
import { readCategoryReference } from '@/services/liveInflation'
import {
  filterSources, groupSources, sortSources, sourceName, sourceSummary, STATUS_LABEL,
  type SourceCategory, type SourceFilter, type SourceSortKey,
} from '@/services/sourceMonitoring'

const ICONS = [ShoppingBasket, Wine, Shirt, House, Armchair, HeartPulse, CarFront, Wifi,
  Gamepad2, GraduationCap, Utensils, Shield, Package]
const STATUS_COLOR: Record<SourceStatus, string> = {
  active: 'bg-down-soft text-down', delayed: 'bg-warn-soft text-warn',
  error: 'bg-up-soft text-up', paused: 'bg-up-soft text-up', unknown: 'bg-surface-muted text-muted',
}
const sourceDate = new Intl.DateTimeFormat('tr-TR', {
  day: '2-digit', month: 'short', year: 'numeric', timeZone: 'Europe/Istanbul',
})
const sourceTime = new Intl.DateTimeFormat('tr-TR', {
  hour: '2-digit', minute: '2-digit', timeZone: 'Europe/Istanbul',
})

function timestamp(value: string | null) {
  if (!value || !Number.isFinite(Date.parse(value))) return '—'
  const date = new Date(value)
  return `${sourceDate.format(date)}, ${sourceTime.format(date).replace(':', '.')}`
}

function StatusBadge({ status }: { status: SourceStatus }) {
  return <span className={cn('inline-flex rounded-md px-2 py-1 text-[11px] font-medium', STATUS_COLOR[status])}>{STATUS_LABEL[status]}</span>
}

function StatusCounts({ active, delayed, inactive, unknown }: ReturnType<typeof sourceSummary>) {
  return <span className="flex flex-wrap gap-x-3 gap-y-1 text-xs font-medium">
    <span className="text-down">{formatNumber(active)} aktif</span>
    <span className="text-warn">{formatNumber(delayed)} gecikmeli</span>
    <span className="text-up">{formatNumber(inactive)} pasif</span>
    <span className="text-muted">{formatNumber(unknown)} bilinmiyor</span>
  </span>
}

function Summary({ summary }: { summary: ReturnType<typeof sourceSummary> }) {
  return (
    <Card className="grid gap-4 p-4 sm:grid-cols-2 sm:p-5 xl:grid-cols-4">
      <dl>
        <dt className="text-xs text-muted">Toplam veri kaynağı</dt>
        <dd className="num mt-1 text-lg font-semibold text-navy">{formatNumber(summary.total)}</dd>
        <dd className="text-xs text-muted">{formatNumber(summary.retailers)} kayıtlı mağaza veya kurum</dd>
      </dl>
      <dl>
        <dt className="text-xs text-muted">Aktarılan fiyat gözlemi</dt>
        <dd className="num mt-1 text-lg font-semibold text-navy">{formatNumber(summary.records)}</dd>
        {summary.missingCounts > 0 && <dd className="text-xs text-muted">{formatNumber(summary.missingCounts)} kaynakta aktarım sayısı yok</dd>}
      </dl>
      <div>
        <p className="mb-2 text-xs text-muted">Kaynak durumları</p>
        <StatusCounts {...summary} />
      </div>
      <dl>
        <dt className="text-xs text-muted">Son başarılı aktarım</dt>
        <dd className="num mt-1 text-lg font-semibold text-navy">{timestamp(summary.latest)}</dd>
      </dl>
    </Card>
  )
}

function SourceTable({ sources, name, pageSize }: { sources: DataSource[]; name: string; pageSize: number }) {
  const [sort, setSort] = useState<SortState<SourceSortKey>>({ key: 'name', direction: 'asc' })
  const [position, setPosition] = useState(0)
  const sorted = useMemo(() => sortSources(sources, sort.key, sort.direction), [sources, sort])
  const names = useMemo(() => {
    const counts = new Map<string, number>()
    for (const source of sources) counts.set(sourceName(source), (counts.get(sourceName(source)) ?? 0) + 1)
    return counts
  }, [sources])
  const pages = Math.ceil(sorted.length / pageSize)
  const page = Math.min(position, Math.max(0, pages - 1))
  const rows = sorted.slice(page * pageSize, (page + 1) * pageSize)
  function toggle(key: SourceSortKey) {
    setPosition(0)
    setSort((prev) => ({ key, direction: prev.key === key ? prev.direction === 'asc' ? 'desc' : 'asc' : key === 'name' ? 'asc' : 'desc' }))
  }
  if (!sources.length) return <EmptyState title="Bu grupta eşleşen kaynak yok" />
  return <>
    <div className="md:hidden">
      <div className="flex flex-wrap items-end gap-2 border-b border-border px-4 py-3">
        <label className="flex flex-col gap-1 text-xs text-muted">Kaynakları sırala
          <select value={sort.key} onChange={(event) => toggle(event.target.value as SourceSortKey)} className="ui-field">
            <option value="name">Kaynak adı</option>
            <option value="lastSuccess">Son başarılı aktarım</option>
            <option value="recordCount">Fiyat gözlemi</option>
            <option value="coverage">Aktarım başarı oranı</option>
            <option value="status">Durum</option>
          </select>
        </label>
        <button type="button" onClick={() => toggle(sort.key)} className="ui-button" aria-label="Sıralama yönünü değiştir">
          {sort.direction === 'asc' ? 'Artan' : 'Azalan'}
        </button>
      </div>
      <ul className="divide-y divide-border">
        {rows.map((source) => <li key={source.id} className="min-w-0 space-y-2 px-4 py-3">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <p className="min-w-0 break-words text-sm font-semibold text-navy">{sourceName(source)}
              {(names.get(sourceName(source)) ?? 0) > 1 && <span className="block break-all text-xs font-normal text-muted">{source.id}</span>}
            </p>
            <StatusBadge status={source.status} />
          </div>
          <p className="break-words text-xs text-muted">{source.retailers.join(', ') || 'Mağaza veya kurum bilgisi yok'}</p>
          <dl className="grid grid-cols-2 gap-2 text-xs">
            {[
              ['Yöntem', source.type ?? '—'], ['Sıklık', source.frequency ?? '—'],
              ['Son başarılı aktarım', timestamp(source.lastSuccess)], ['Fiyat gözlemi', formatNumber(source.recordCount)],
              ['Aktarım başarı oranı', formatPercent(source.coverage, 1)],
            ].map(([label, value]) => <div key={label}>
              <dt className="text-muted">{label}</dt><dd className="num mt-0.5 break-words text-navy">{value}</dd>
            </div>)}
          </dl>
        </li>)}
      </ul>
    </div>
    <div className="hidden max-h-[29rem] overflow-auto motion-safe:animate-[source-panel-enter_160ms_ease-out] md:block"
      tabIndex={0} role="region" aria-label={`${name} kaynak tablosu`}>
      <table className="w-full min-w-[1050px] text-sm">
        <caption className="sr-only">{name} veri kaynakları</caption>
        <thead className={cn(tableHeadClass, 'sticky top-0 z-10')}>
          <tr>
            <SortableHeader sortKey="name" sort={sort} onSort={toggle}>Kaynak</SortableHeader>
            <th scope="col" className="px-4 py-2.5 text-left font-medium">Mağaza / kurum</th>
            <th scope="col" className="px-4 py-2.5 text-left font-medium">Yöntem</th>
            <th scope="col" className="px-4 py-2.5 text-left font-medium">Sıklık</th>
            <SortableHeader sortKey="lastSuccess" sort={sort} onSort={toggle}>Son başarılı aktarım</SortableHeader>
            <SortableHeader sortKey="recordCount" sort={sort} onSort={toggle} align="right">Fiyat gözlemi</SortableHeader>
            <SortableHeader sortKey="coverage" sort={sort} onSort={toggle} align="right">Aktarım başarı oranı</SortableHeader>
            <SortableHeader sortKey="status" sort={sort} onSort={toggle}>Durum</SortableHeader>
          </tr>
        </thead>
        <tbody>{rows.map((source) => (
          <tr key={source.id} className={tableRowClass}>
            <td className="px-4 py-2.5 font-medium text-navy" title={source.id}>
              {sourceName(source)}
              {(names.get(sourceName(source)) ?? 0) > 1 && <span className="block text-xs font-normal text-muted">{source.id}</span>}
            </td>
            <td className="px-4 py-2.5 text-muted">{source.retailers.join(', ') || '—'}</td>
            <td className="px-4 py-2.5 text-muted">{source.type ?? '—'}</td>
            <td className="px-4 py-2.5 text-muted">{source.frequency ?? '—'}</td>
            <td className="num whitespace-nowrap px-4 py-2.5 text-xs text-muted">{timestamp(source.lastSuccess)}</td>
            <td className="num whitespace-nowrap px-4 py-2.5 text-right">{formatNumber(source.recordCount)}</td>
            <td className="num px-4 py-2.5 text-right">{formatPercent(source.coverage, 1)}</td>
            <td className="px-4 py-2.5"><StatusBadge status={source.status} /></td>
          </tr>
        ))}</tbody>
      </table>
    </div>
    {pages > 1 && <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-2 text-xs text-muted">
      <p aria-live="polite">{formatNumber(page * pageSize + 1)}–{formatNumber(page * pageSize + rows.length)} / {formatNumber(sorted.length)} kaynak</p>
      <div className="flex gap-2">
        <button type="button" disabled={page === 0} onClick={() => setPosition(page - 1)} className="rounded border border-border px-3 py-1 disabled:opacity-40">Önceki</button>
        <button type="button" disabled={page === pages - 1} onClick={() => setPosition(page + 1)} className="rounded border border-border px-3 py-1 disabled:opacity-40">Sonraki</button>
      </div>
    </div>}
  </>
}

function SourcePanel({ category, summary, rows, open, toggle, filtered, search, filterKey }: {
  category: SourceCategory; summary: ReturnType<typeof sourceSummary>; rows: DataSource[]
  open: boolean; toggle: () => void; filtered: boolean; search: boolean; filterKey: string
}) {
  const Icon = ICONS[Number(category.code) - 1] ?? Database
  const contentId = `source-group-${category.code || 'other'}`
  return <section className="min-w-0 overflow-hidden">
    <h2>
      <button type="button" id={`${contentId}-header`} aria-expanded={open} aria-controls={contentId} onClick={toggle}
        className="grid w-full min-w-0 grid-cols-[auto_minmax(0,1fr)_auto] items-start gap-3 p-4 text-left hover:bg-surface-muted focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-accent">
        <span className="grid size-9 place-items-center rounded-lg bg-surface-muted text-navy"><Icon className="size-[18px]" aria-hidden="true" /></span>
        <span className="grid min-w-0 gap-2 md:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)] md:gap-4">
          <span className="flex min-w-0 flex-col gap-1">
            <span className="text-sm font-semibold text-navy">{category.code && <span className="num mr-1 text-muted">{category.code}{' '}</span>}{category.name}</span>
            <span className="text-xs font-normal text-muted">
              {formatNumber(summary.total)} kaynak · {formatNumber(summary.records)} fiyat gözlemi
              {summary.missingCounts > 0 && <span> · {formatNumber(summary.missingCounts)} kaynağın sayısı yok</span>}
              {filtered && <span className="font-medium text-accent"> · {formatNumber(rows.length)} eşleşme</span>}
            </span>
          </span>
          <span className="flex flex-col items-start gap-1">
            <StatusCounts {...summary} />
            <span className="text-xs font-normal text-muted">Son aktarım <span className="num">{timestamp(summary.latest)}</span></span>
          </span>
        </span>
        <ChevronDown className={cn('mt-1 size-4 text-muted motion-safe:transition-transform', open && 'rotate-180')} aria-hidden="true" />
      </button>
    </h2>
    <div id={contentId} aria-labelledby={`${contentId}-header`} hidden={!open} className="min-w-0 border-t border-border">
      {open && <SourceTable key={filterKey} sources={rows} name={category.name} pageSize={search ? 8 : 24} />}
    </div>
  </section>
}

const LOAD_KEY = 'real-source-monitoring'

export function SourcesPage() {
  const { meta } = useDateRange()
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState<SourceFilter>('all')
  const [opened, setOpened] = useState<string | null>(null)
  const [closedMatches, setClosedMatches] = useState<string[]>([])
  const { data, error, mutate } = useSWR(LOAD_KEY, async () => {
    const [sources, categories] = await Promise.all([httpApi.getDataSources(), readCategoryReference()])
    return groupSources(categories, sources)
  })
  const grouped = useMemo(() => {
    if (!data) return []
    const groups = data.unclassified.length
      ? [...data.groups, { code: '', name: 'Sınıflanmamış kaynaklar', sources: data.unclassified }] : data.groups
    return groups.map((group) => ({ ...group, summary: sourceSummary(group.sources) }))
  }, [data])
  const summary = useMemo(() => data ? sourceSummary(data.sources) : null, [data])
  const search = query.trim().length > 0
  const filtered = search || status !== 'all'
  const panels = useMemo(() => grouped.map((group) => ({
    ...group, matches: filterSources(group.sources, group, query, status),
  })), [grouped, query, status])
  const matchCount = panels.reduce((count, panel) => count + panel.matches.length, 0)

  return <div className="flex min-w-0 flex-col gap-5">
    <header className="space-y-4 rounded-2xl border border-border bg-surface-muted p-5 sm:p-8">
      <PageIntro heading="h1" title="Veri kaynakları"
        description="Fiyatların toplandığı kaynakları, ilgili mağaza ve platformları ve yayımlanan aktarım durumunu inceleyin." />
      <dl className="grid gap-3 border-t border-border pt-3 text-sm sm:grid-cols-2">
        <div><dt className="text-xs text-muted">Platformda bildirilen dönemler</dt>
          <dd className="num mt-1 font-medium">{meta?.firstPeriod && meta?.dataThrough
            ? `${formatPeriod(meta.firstPeriod, 'long')} – ${formatPeriod(meta.dataThrough, 'long')}` : '—'}</dd></div>
        <div><dt className="text-xs text-muted">Platformdaki son başarılı veri alımı</dt>
          <dd className="num mt-1 font-medium">{timestamp(meta?.lastSuccessfulIngestion ?? null)}</dd></div>
      </dl>
      <p className="max-w-3xl text-sm leading-relaxed text-muted">
        Başarılı aktarım bir kaynakta tüm fiyatların bulunduğunu göstermez. Kaynak başına ilk ve son fiyat gözlem tarihi bu listede yayımlanmıyor.
      </p>
    </header>
    {error ? <Card><ErrorState error={error} onRetry={() => mutate()} /></Card> : !summary ? (
      <div role="status" aria-label="Kaynaklar yükleniyor" className="flex flex-col gap-3">
        <Skeleton className="h-24" />
        {Array.from({ length: 6 }, (_, index) => <Skeleton key={index} className="h-20" />)}
      </div>
    ) : <>
      <Summary summary={summary} />
      <Card className="flex flex-col gap-3 p-4 sm:flex-row sm:flex-wrap sm:items-end">
        <label className="flex min-w-0 flex-1 flex-col gap-1.5 text-xs font-medium text-muted">
          Kaynak ara
          <span className="flex min-w-0 items-center gap-2 rounded-lg border border-border px-3 focus-within:border-accent">
            <Search className="size-4 shrink-0" aria-hidden="true" />
            <input type="search" value={query} onChange={(event) => { setQuery(event.target.value); setClosedMatches([]) }}
              placeholder="Kaynak, mağaza, kurum veya COICOP" className="h-10 min-w-0 flex-1" />
          </span>
        </label>
        <label className="flex flex-col gap-1.5 text-xs font-medium text-muted">
          Kaynak durumu
          <select value={status} onChange={(event) => { setStatus(event.target.value as SourceFilter); setClosedMatches([]) }}
            className="ui-field">
            <option value="all">Tüm kaynaklar</option><option value="active">Aktif</option>
            <option value="delayed">Gecikmeli</option><option value="inactive">Pasif veya başarısız</option>
            <option value="unknown">Bilinmiyor</option>
          </select>
        </label>
        {filtered && <button type="button" className="ui-button"
          onClick={() => { setQuery(''); setStatus('all'); setClosedMatches([]) }}>Filtreleri temizle</button>}
      </Card>
      {filtered && <p aria-live="polite" className="text-sm text-muted">{formatNumber(matchCount)} eşleşen kaynak</p>}
      {filtered && matchCount === 0 && <Card><EmptyState title="Eşleşen kaynak bulunamadı" description="Arama terimini veya kaynak durumunu değiştirin." /></Card>}
      {panels.length > 0 && <div className="divide-y divide-border overflow-hidden rounded-xl border border-border bg-surface">
        {(search ? panels.filter((panel) => panel.matches.length > 0) : panels).map((panel) => {
        const open = search ? !closedMatches.includes(panel.code) : opened === panel.code
        function toggle() {
          if (search) setClosedMatches((previous) => open ? [...previous, panel.code] : previous.filter((code) => code !== panel.code))
          else setOpened(open ? null : panel.code)
        }
        return <SourcePanel key={panel.code} category={panel} summary={panel.summary} rows={panel.matches}
          open={open} toggle={toggle} filtered={filtered} search={search} filterKey={`${query}:${status}`} />
        })}
      </div>}
      <p className="text-xs leading-relaxed text-muted">Aktarım başarı oranı, kabul edilen satırların kabul ve ret toplamındaki payıdır. Çizgi, kaynak için doğrulanabilir ölçüm bulunmadığını gösterir.</p>
    </>}
  </div>
}

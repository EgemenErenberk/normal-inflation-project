import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { Search, X } from 'lucide-react'
import { env } from '@/config/env'
import type { CoicopCode, ProductPrice } from '@/types'
import { usePrices, useProductHistory, useRetailers } from '@/hooks/useInflationData'
import { useSortable } from '@/hooks/useSortable'
import { demoCategories, isUsingMockData } from '@/services'
import { useDateRange } from '@/context/DateRangeContext'
import { useCategoryReference } from './LiveInflationPage'
import { formatCurrency, formatDate, formatNumber } from '@/lib/format'
import { cn } from '@/lib/utils'
import { Card, CardHeader } from '@/components/ui/Card'
import { ChangeBadge } from '@/components/ui/ChangeBadge'
import { Select } from '@/components/ui/Controls'
import { EmptyState, ErrorState, Skeleton } from '@/components/ui/States'
import { SortableHeader, tableHeadClass, tableRowClass } from '@/components/ui/Table'
import { PriceHistoryChart } from '@/components/charts/PriceHistoryChart'
import { DemoNotice, PageIntro } from '@/components/layout/PageIntro'

type SortKey = 'productId' | 'coicopCode' | 'retailerName' | 'date' | 'price' | 'change'

const ACCESSORS: Record<SortKey, (p: ProductPrice) => string | number | null> = {
  productId: (p) => p.productId,
  coicopCode: (p) => p.coicopCode,
  retailerName: (p) => p.retailerName,
  date: (p) => p.date,
  price: (p) => p.price,
  change: (p) => p.change,
}

const PAGE_SIZE = 25
const PRICE_SORT: { value: SortKey; label: string }[] = [
  { value: 'productId', label: 'Ürün kimliği' }, { value: 'coicopCode', label: 'COICOP' },
  { value: 'retailerName', label: 'Mağaza' }, { value: 'date', label: 'Tarih' },
  { value: 'price', label: 'Gözlenen fiyat' }, { value: 'change', label: 'İlk gözleme göre değişim' },
]

function ProductHistoryPanel({ productId, onClose }: { productId: string; onClose: () => void }) {
  const { data, error, isLoading, mutate } = useProductHistory(productId)
  const first = data?.observations[0]?.price
  const last = data?.observations.at(-1)?.price

  return (
    <Card>
      <CardHeader
        title={
          <span className="flex items-center gap-2">
            Fiyat geçmişi <span className="num rounded bg-surface-muted px-1.5 py-0.5 text-xs ring-1 ring-border">{productId}</span>
          </span>
        }
        description={
          data
            ? [data.displayName, data.coicopCode, data.retailerName, data.unit].filter(Boolean).join(' · ')
            : error ? 'Ürün gözlemleri alınamadı.' : 'Yükleniyor…'
        }
        actions={
          <button
            type="button"
            onClick={onClose}
            className="rounded-md p-1.5 text-muted hover:bg-surface-muted hover:text-navy"
            aria-label="Fiyat geçmişini kapat"
          >
            <X className="size-4" aria-hidden="true" />
          </button>
        }
      />
      <div className="p-5">
        {error ? (
          <ErrorState error={error} onRetry={() => mutate()} />
        ) : isLoading || !data ? (
          <Skeleton className="h-64" />
        ) : !data.observations.length ? (
          <EmptyState title="Fiyat gözlemi yok" description="Bu ürünün seçili aralıkta kayıtlı fiyatı bulunmuyor." />
        ) : (
          <>
            {data.observations.length >= 2 ? <PriceHistoryChart data={data.observations} unit={data.unit} />
              : <p className="text-sm text-muted">Bu aralıkta tek fiyat gözlemi var.</p>}
            {data.observations.length >= 2 && first != null && first > 0 && last != null && (
              <dl className="mt-3 grid grid-cols-3 gap-3 border-t border-border pt-3 text-xs">
                <div>
                  <dt className="text-subtle">İlk gözlem</dt>
                  <dd className="num mt-0.5 font-medium">{formatCurrency(first)}</dd>
                </div>
                <div>
                  <dt className="text-subtle">Son gözlem</dt>
                  <dd className="num mt-0.5 font-medium">{formatCurrency(last)}</dd>
                </div>
                <div>
                  <dt className="text-subtle">Değişim</dt>
                  <dd className="mt-0.5">
                    <ChangeBadge value={((last - first) / first) * 100} unit="percent" />
                  </dd>
                </div>
              </dl>
            )}
            <details className="mt-4 rounded-control border border-border px-3 py-2 text-sm"
              open={data.observations.length === 1 || undefined}>
              <summary className="cursor-pointer py-1 font-medium text-accent">Tarihe göre gözlenen fiyatlar</summary>
              <table className="mt-2 w-full text-left">
                <caption className="sr-only">Seçilen ürünün kaydedilen fiyatları</caption>
                <thead><tr><th scope="col">Gözlem tarihi</th><th scope="col">Fiyat</th></tr></thead>
                <tbody>{data.observations.map((observation) => <tr key={observation.date} className="border-t border-border">
                  <td className="py-2">{formatDate(observation.date)}</td>
                  <td className="num py-2">{formatCurrency(observation.price)}{data.unit && ` / ${data.unit}`}</td>
                </tr>)}</tbody>
              </table>
            </details>
          </>
        )}
      </div>
    </Card>
  )
}

export function PricesPage() {
  const [params, setParams] = useSearchParams()
  const [searchInput, setSearchInput] = useState(params.get('q') ?? '')
  const [page, setPage] = useState(0)
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const historyPanel = useRef<HTMLElement>(null)
  const historyTrigger = useRef<HTMLButtonElement | null>(null)

  const filters = {
    retailerId: params.get('magaza') ?? undefined,
    categoryCode: (params.get('kategori') as CoicopCode | null) ?? undefined,
    search: params.get('q') ?? undefined,
  }

  const { range, metaError, retryMeta } = useDateRange()
  const categories = useCategoryReference(!isUsingMockData)
  const categoryOptions = isUsingMockData ? demoCategories : (categories.data ?? [])
  const { data: retailers, error: retailerError, mutate: retryRetailers } = useRetailers()
  const { data, error, isLoading, isValidating, mutate } = usePrices({ ...filters, ...(!isUsingMockData && { limit: PAGE_SIZE + 1, offset: page * PAGE_SIZE }) })
  const { sorted, sort, toggle } = useSortable<ProductPrice, SortKey>(isUsingMockData ? data : data?.slice(0, PAGE_SIZE), ACCESSORS, { key: 'change', direction: 'desc' })
  useEffect(() => {
    if (selectedId) historyPanel.current?.focus()
  }, [selectedId])

  useEffect(() => {
    setSearchInput(params.get('q') ?? '')
  }, [params])

  useEffect(() => {
    setPage(0)
  }, [filters.retailerId, filters.categoryCode, filters.search, range?.start, range?.end, sort.key, sort.direction])

  useEffect(() => {
    setSelectedId(null)
  }, [filters.retailerId, filters.categoryCode, filters.search, range?.start, range?.end, page])

  const updateParam = (key: string, value: string) => {
    const next = new URLSearchParams(params)
    if (value) next.set(key, value)
    else next.delete(key)
    setParams(next, { replace: true })
  }

  useEffect(() => {
    const handle = setTimeout(() => {
      if ((params.get('q') ?? '') !== searchInput.trim()) updateParam('q', searchInput.trim())
    }, 300)
    return () => clearTimeout(handle)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchInput])

  const hasFilters = Boolean(filters.retailerId || filters.categoryCode || filters.search)
  const pageCount = Math.max(1, Math.ceil(sorted.length / PAGE_SIZE))
  const visible = isUsingMockData ? sorted.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE) : sorted
  const hasNext = isUsingMockData ? page < pageCount - 1 : (data?.length ?? 0) > PAGE_SIZE && (page + 1) * PAGE_SIZE <= 10000

  return (
    <div className="flex min-w-0 flex-col gap-5">
      <header className="rounded-xl border border-border bg-surface-muted p-5 sm:p-7">
        <PageIntro title="Mağaza fiyat gözlemleri"
          description="Belirli mağaza ve ürünlerin kaydedilmiş fiyatlarını karşılaştırın. Değişim, seçilen aralıktaki ilk ve son gözlem arasındadır. Sıralama yalnızca görünen sayfaya uygulanır." />
        {env.preliminaryDashboard && <Link to="/kesfet" className="footer-link mt-3 inline-block text-sm">
          Tüketim kalemi enflasyonunu keşfet
        </Link>}
      </header>
      <DemoNotice />
      {categories.error && <p role="status" className="ui-status bg-warn-soft text-warn">
        Kategori seçenekleri alınamadı. <button type="button" className="underline underline-offset-2"
          onClick={() => void categories.mutate()}>Yenile</button>
      </p>}
      {retailerError && <p role="status" className="ui-status bg-warn-soft text-warn">
        Mağaza seçenekleri alınamadı. <button type="button" className="underline underline-offset-2"
          onClick={() => void retryRetailers()}>Yenile</button>
      </p>}

      <Card>
        <div className="grid gap-3 border-b border-border p-4 sm:grid-cols-2 lg:grid-cols-[minmax(0,1.4fr)_repeat(2,minmax(0,1fr))_auto] lg:items-end sm:p-5">
          <div className="flex min-w-0 flex-col gap-1 sm:col-span-2 lg:col-span-1">
            <label htmlFor="price-search" className="text-[11px] font-medium uppercase tracking-wide text-subtle">
              Ara
            </label>
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-subtle" aria-hidden="true" />
              <input
                id="price-search"
                type="search"
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                placeholder="Ürün ID, COICOP kodu veya etiket"
                className="ui-field w-full pl-9"
              />
            </div>
          </div>
          <Select
            label="Mağaza"
            disabled={!retailers?.length}
            value={filters.retailerId ?? ''}
            onChange={(e) => updateParam('magaza', e.target.value)}
            placeholder="Tüm mağazalar"
            options={(retailers ?? []).map((r) => ({ value: r.id, label: r.name }))}
          />
          <Select
            label="Kategori"
            disabled={!categoryOptions.length}
            value={filters.categoryCode ?? ''}
            onChange={(e) => updateParam('kategori', e.target.value)}
            placeholder="Tüm kategoriler"
            options={categoryOptions.map((c) => ({ value: c.code, label: `${c.code} · ${c.name}` }))}
          />
          <button
            type="button"
            disabled={!hasFilters}
            onClick={() => {
              setSearchInput('')
              setParams({}, { replace: true })
            }}
            className="ui-button"
          >
            Temizle
          </button>
        </div>

        <div className="flex items-center justify-between gap-3 px-4 py-2.5 text-xs text-muted sm:px-5">
          <p aria-live="polite">
            {data ? (
              <>
                <span className="num font-medium text-ink">{formatNumber(isUsingMockData ? sorted.length : visible.length)}</span> {isUsingMockData ? 'ürün gözlemi' : 'ürün bu sayfada'}
              </>
            ) : (
              error || metaError ? 'Fiyat gözlemleri alınamadı' : 'Yükleniyor…'
            )}
            {isValidating && data && <span className="ml-2 text-subtle">güncelleniyor…</span>}
          </p>
          {data && <p className="hidden sm:block">Fiyat geçmişi için ürün kimliğini açın.</p>}
        </div>

        {metaError ? <ErrorState error={metaError} onRetry={retryMeta} /> : error ? (
          <ErrorState error={error} onRetry={() => mutate()} />
        ) : <>
          <div className="border-t border-border sm:hidden">
            {isLoading || !range ? <p role="status" className="p-4 text-sm text-muted">Fiyat gözlemleri yükleniyor…</p>
              : !visible.length ? <EmptyState title="Eşleşen ürün bulunamadı"
                description="Seçilen filtre ve tarihlerde eşleşen fiyat gözlemi bulunamadı." />
                : <>
                  <div className="flex flex-wrap items-end gap-2 border-b border-border px-4 py-3">
                    <label className="flex flex-col gap-1 text-xs text-muted">Sırala
                      <select value={sort.key} onChange={(event) => toggle(event.target.value as SortKey)} className="ui-field">
                        {PRICE_SORT.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
                      </select>
                    </label>
                    <button type="button" onClick={() => toggle(sort.key)} className="ui-button" aria-label="Sıralama yönünü değiştir">
                      {sort.direction === 'asc' ? 'Artan' : 'Azalan'}
                    </button>
                  </div>
                  <ul className="divide-y divide-border">
                    {visible.map((price) => <li key={price.productId} className="min-w-0 space-y-2 px-4 py-3">
                      <button type="button" aria-pressed={selectedId === price.productId}
                        className="break-all text-left text-sm font-medium text-accent underline underline-offset-4"
                        onClick={(event) => { historyTrigger.current = event.currentTarget; setSelectedId(price.productId) }}>
                        {price.displayName || price.productId}
                        <span className="sr-only"> · fiyat geçmişi</span>
                      </button>
                      <p className="break-words text-xs text-muted">{price.retailerName} · {formatDate(price.date)} · COICOP {price.coicopCode}</p>
                      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm">
                        <span className="num font-semibold">{formatCurrency(price.price)} {price.unit && <span className="text-xs font-normal text-muted">/ {price.unit}</span>}</span>
                        <span className="text-xs text-muted">İlk gözleme göre <ChangeBadge value={price.change} unit="percent" /></span>
                      </div>
                    </li>)}
                  </ul>
                </>}
          </div>
          <div className="hidden overflow-x-auto border-t border-border sm:block" tabIndex={0} role="region" aria-label="Ürün fiyat gözlemleri">
            <table className="w-full min-w-[780px] text-sm">
              <caption className="sr-only">Ürün fiyat gözlemleri</caption>
              <thead className={tableHeadClass}>
                <tr>
                  <SortableHeader sortKey="productId" sort={sort} onSort={toggle}>Ürün ID</SortableHeader>
                  <SortableHeader sortKey="coicopCode" sort={sort} onSort={toggle}>COICOP</SortableHeader>
                  <SortableHeader sortKey="retailerName" sort={sort} onSort={toggle}>Mağaza</SortableHeader>
                  <SortableHeader sortKey="date" sort={sort} onSort={toggle}>Tarih</SortableHeader>
                  <SortableHeader sortKey="price" sort={sort} onSort={toggle} align="right">{isUsingMockData ? 'Fiyat' : 'Son gözlenen fiyat'}</SortableHeader>
                  <SortableHeader sortKey="change" sort={sort} onSort={toggle} align="right">{isUsingMockData ? 'Değişim' : 'İlk gözleme göre'}</SortableHeader>
                </tr>
              </thead>
              <tbody>
                {(isLoading || !range) && !data ? (
                  Array.from({ length: 8 }, (_, i) => (
                    <tr key={i} className={tableRowClass}>
                      <td colSpan={6} className="px-4 py-3">
                        <Skeleton className="h-5" />
                      </td>
                    </tr>
                  ))
                ) : visible.length === 0 ? (
                  <tr>
                    <td colSpan={6}>
                      <EmptyState
                        title="Eşleşen ürün bulunamadı"
                        description="Seçilen filtre ve tarihlerde eşleşen fiyat gözlemi bulunamadı."
                      />
                    </td>
                  </tr>
                ) : (
                  visible.map((p) => {
                    const active = p.productId === selectedId
                    return (
                      <tr
                        key={p.productId}
                        onClick={(event) => {
                          historyTrigger.current = event.currentTarget.querySelector('button')
                          setSelectedId(p.productId)
                        }}
                        className={cn(tableRowClass, 'cursor-pointer hover:bg-surface-muted', active && 'bg-accent-soft/60')}
                      >
                        <td className="px-4 py-2.5">
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation()
                              historyTrigger.current = e.currentTarget
                              setSelectedId(p.productId)
                            }}
                            aria-pressed={active}
                            className="num text-left text-xs font-medium text-navy hover:text-accent"
                          >
                            {p.productId}
                          </button>
                          {p.displayName && <p className="mt-0.5 max-w-56 truncate text-[11px] text-subtle">{p.displayName}</p>}
                        </td>
                        <td className="num px-4 py-2.5 text-xs text-muted">{p.coicopCode}</td>
                        <td className="px-4 py-2.5 text-ink">{p.retailerName}</td>
                        <td className="num px-4 py-2.5 text-xs text-muted">{formatDate(p.date)}</td>
                        <td className="num px-4 py-2.5 text-right font-medium text-navy">
                          {formatCurrency(p.price)}
                          {p.unit && <span className="ml-1 text-[11px] font-normal text-subtle">/ {p.unit}</span>}
                        </td>
                        <td className="px-4 py-2.5 text-right">
                          <ChangeBadge value={p.change} unit="percent" />
                        </td>
                      </tr>
                    )
                  })
                )}
              </tbody>
            </table>
          </div>
        </>}

        {(page > 0 || hasNext) && (
          <nav aria-label="Sayfalama" className="flex items-center justify-between gap-3 border-t border-border px-4 py-3 text-xs sm:px-5">
            <p className="text-muted">
              Sayfa <span className="num text-ink">{page + 1}</span>{isUsingMockData && <> / <span className="num">{pageCount}</span></>}
            </p>
            <div className="flex gap-2">
              <button
                type="button"
                disabled={page === 0}
                onClick={() => setPage((p) => p - 1)}
                className="rounded-lg border border-border px-3 py-1.5 font-medium text-navy hover:bg-surface-muted disabled:opacity-40"
              >
                Önceki
              </button>
              <button
                type="button"
                disabled={!hasNext || isValidating}
                onClick={() => setPage((p) => p + 1)}
                className="rounded-lg border border-border px-3 py-1.5 font-medium text-navy hover:bg-surface-muted disabled:opacity-40"
              >
                Sonraki
              </button>
            </div>
          </nav>
        )}
      </Card>

      {selectedId && visible.some((row) => row.productId === selectedId) && (
        <section ref={historyPanel} tabIndex={-1} aria-label="Seçilen ürünün fiyat geçmişi">
          <ProductHistoryPanel productId={selectedId} onClose={() => {
            setSelectedId(null)
            historyTrigger.current?.focus()
          }} />
        </section>
      )}
    </div>
  )
}

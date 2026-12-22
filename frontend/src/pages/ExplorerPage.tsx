import { useEffect, useRef, useState } from 'react'
import { Search } from 'lucide-react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import useSWR from 'swr'
import { ExplorerRankings } from '@/components/explorer/ExplorerRankings'
import { ExplorerDetail } from '@/components/explorer/ExplorerDetail'
import { ExplorerResults, ExplorerStale } from '@/components/explorer/ExplorerResults'
import { EmptyState, ErrorState, LoadingState } from '@/components/ui/States'
import { formatDate, formatPeriod } from '@/lib/format'
import { explorerApi, SEARCH_LIMIT } from '@/services/explorerApi'
import { coicopCode, explorerUrl, matchesRevision, publicationMonth } from '@/services/explorerPresentation'
import { getPreviewHistoryMeta } from '@/services/preliminaryInflation'

const suggestions = ['süt', 'ekmek', 'et', 'benzin', 'telefon']
export function ExplorerPage() {
  const { code } = useParams()
  const heading = useRef<HTMLHeadingElement>(null)
  const previousCode = useRef(code)
  const [params, setParams] = useSearchParams()
  const history = useSWR('preview-history-meta', getPreviewHistoryMeta)
  const requestedMonth = params.get('ay')
  const validMonth = !!requestedMonth && publicationMonth.test(requestedMonth) && !requestedMonth.startsWith('0000')
  const period = (validMonth ? requestedMonth : history.data?.last) ?? ''
  const months = history.data?.available_months ?? []
  const options = Array.from(new Set([...months, ...(period ? [period] : [])])).sort().reverse()
  const rawQuery = (params.get('q') ?? '').slice(0, 120)
  const query = rawQuery.trim()
  const revision = useSWR(period ? ['explorer-revision', period] : null, () => explorerApi.revision(period))
  const selected = revision.data?.data.find((row) => row.period === period)?.revision
  const stale = history.data?.history_status === 'stale' || !!revision.data?.stale

  useEffect(() => {
    if (previousCode.current !== code) heading.current?.focus()
    previousCode.current = code
  }, [code])

  function updateMonth(month: string) {
    const next = new URLSearchParams(params)
    next.set('ay', month)
    setParams(next)
  }

  function updateQuery(value: string, replace: boolean) {
    const next = new URLSearchParams(params)
    if (period) next.set('ay', period)
    if (value) next.set('q', value)
    else next.delete('q')
    setParams(next, { replace })
  }

  return <div className="space-y-6">
    <section className={`rounded-2xl border border-border bg-surface-muted px-5 sm:px-8 ${code ? 'py-4' : 'py-6 sm:py-8'}`}>
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="max-w-xl">
          <h1 ref={heading} tabIndex={-1} className={`leading-tight font-semibold tracking-tight text-navy ${code ? 'text-xl' : 'text-3xl sm:text-4xl'}`}>
            Enflasyonu keşfet
          </h1>
          {!code && <p className="mt-2 text-sm leading-relaxed text-muted">
            Ekmekten benzine, tüketim kalemlerinin aylık fiyat değişimini ve genel enflasyona katkısını inceleyin.
          </p>}
        </div>
        <div>
          <label className="flex flex-col gap-1 text-xs font-medium text-muted">Yayın ayı
            <select className="ui-field" value={period} onChange={(event) => updateMonth(event.target.value)}
              disabled={!options.length}>
              {!options.length && <option value="">Yayın ayı yok</option>}
              {options.map((month) => <option value={month} key={month}>{formatPeriod(month, 'long')}</option>)}
            </select>
          </label>
          {!code && selected && <p className="mt-2 text-xs text-muted">
            {selected.headline_closed === true ? 'Kapanmış dönem' : selected.headline_closed === false ? 'Geçici yayın' : 'Kapanış durumu bilinmiyor'}
            {' · '}Veri kesimi {formatDate(selected.provenance.observation_cutoff)}
          </p>}
        </div>
      </div>
      {requestedMonth && !validMonth && <p className="mt-3 text-sm text-warn">Geçersiz yayın ayı. Son erişilebilir ay seçildi.</p>}
      {!code && <form role="search" aria-label="COICOP araması" className="mt-5 max-w-2xl"
        onSubmit={(event) => { event.preventDefault(); updateQuery(query, true) }}>
        <label htmlFor="explorer-search" className="text-sm font-medium">Tüketim kalemi veya kategori ara</label>
        <div className="relative mt-2">
          <Search size={18} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-muted" aria-hidden="true" />
          <input type="search" id="explorer-search" value={rawQuery} placeholder="Ad veya COICOP kodu"
            maxLength={120} className="ui-field min-h-11 w-full pl-10" onChange={(event) => updateQuery(event.target.value, true)} />
        </div>
        <ul className="mt-3 flex flex-wrap gap-2" aria-label="Arama önerileri">
          {suggestions.map((suggestion) => <li key={suggestion}>
            <button type="button" className="min-h-8 rounded-full border border-border-strong px-3 text-xs font-medium text-accent hover:bg-accent-soft"
              onClick={() => updateQuery(suggestion, false)}>{suggestion}</button>
          </li>)}
        </ul>
      </form>}
    </section>

    <ExplorerStale stale={stale} />
    {history.error && !period ? <ErrorState error={history.error} onRetry={() => void history.mutate()} />
      : !period ? history.data === undefined ? <LoadingState /> : <EmptyState title="Yayımlanmış karşılaştırma bulunmuyor" />
        : revision.error ? <ErrorState error={revision.error} onRetry={() => void revision.mutate()} />
          : !revision.data ? <LoadingState />
            : <>
              {!selected && <p role="status" className="ui-status bg-warn-soft text-warn">
                Bu ay için yayın yok. Sınıflandırmayı ve varsa önceki ayların sonuçlarını inceleyebilirsiniz.
              </p>}
              {code ? coicopCode.test(code)
                ? <ExplorerDetail key={code} period={period} digest={selected?.digest ?? null} code={code} query={query}
                  refresh={() => void revision.mutate()} />
                : <EmptyState title="Geçersiz COICOP kodu" action={<Link className="footer-link" to={explorerUrl(undefined, period, query)}>Keşfe dön</Link>} />
                : <ExplorerOverview period={period} digest={selected?.digest ?? null} query={query}
                  refresh={() => void revision.mutate()} />}
            </>}
    <p className="border-t border-border pt-3 text-sm text-muted">
      Mağaza veya tekil ürün fiyatı arıyorsanız <Link to="/fiyatlar" className="footer-link font-medium">fiyat gözlemlerini inceleyin.</Link>
    </p>
  </div>
}

function ExplorerOverview({ period, digest, query, refresh }: {
  period: string; digest: string | null; query: string; refresh: () => void
}) {
  const [debounced, setDebounced] = useState(query)
  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(query), 300)
    return () => window.clearTimeout(timer)
  }, [query])
  const waiting = !!query && debounced !== query
  const result = useSWR(waiting ? null : ['explorer-results', period, digest, query],
    () => query ? explorerApi.search(period, query) : explorerApi.roots(period))
  const rows = result.data?.data
  const scope = query ? `Arama: ${query}` : 'Ana kategoriler'
  return <div className="space-y-7">
    <section className="space-y-3">
      <h2 className="text-xl font-semibold tracking-tight sm:text-2xl">{query ? 'Arama sonuçları' : 'Ana kategoriler'}</h2>
      {query && <p className="text-sm text-muted">Arama en çok {SEARCH_LIMIT} eşleşme getirir. Sıralama ve CSV yalnızca bu sonuçları kapsar.</p>}
      {waiting ? <LoadingState />
        : result.error ? <ErrorState error={result.error} onRetry={() => void result.mutate()} />
          : !rows ? <LoadingState />
            : !matchesRevision(rows, period, digest) ? <ErrorState
              error={new Error('Seçili yayının revizyonu değişti. Sonuçları yenileyin.')}
              onRetry={() => { refresh(); void result.mutate() }} />
              : <>
                <ExplorerStale stale={result.data?.stale ?? false} />
                {rows.length ? <ExplorerResults key={`${period}:${query}`} rows={rows} period={period} query={query}
                  scope={scope} stale={result.data?.stale ?? false} />
                  : <EmptyState title={query ? 'Eşleşme bulunamadı' : 'Kategori bulunamadı'}
                    description={query ? 'Türkçe veya İngilizce bir ad ya da COICOP kodu deneyin.' : undefined} />}
              </>}
    </section>
    {!query && <ExplorerRankings period={period} digest={digest} refresh={refresh} />}
  </div>
}

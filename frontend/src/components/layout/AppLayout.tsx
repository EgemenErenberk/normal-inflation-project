import { Suspense, useEffect } from 'react'
import { Link, Outlet, useLocation } from 'react-router-dom'
import { Topbar } from './Topbar'
import { findNavItem } from '@/config/navigation'
import { useDateRange } from '@/context/DateRangeContext'
import { ErrorState, LoadingState } from '@/components/ui/States'
import { DemoBadge } from '@/components/ui/Controls'

export function AppLayout() {
  const { pathname } = useLocation()
  const { meta, metaError, retryMeta, previewHistoryStale, previewPage } = useDateRange()
  const item = findNavItem(pathname)

  useEffect(() => {
    document.title = item ? `${item.label} | Enflasyon Analizi` : 'Sayfa bulunamadı | Enflasyon Analizi'
  }, [item])

  return (
    <div className="flex min-h-dvh flex-col">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-md focus:bg-surface focus:px-3 focus:py-2 focus:text-sm"
      >
        İçeriğe geç
      </a>
      <Topbar />
      <main id="main-content" tabIndex={-1} className="site-container flex-1 py-6 lg:py-8">
        {meta?.isDemo && <DemoBadge className="mb-4" />}
        {previewHistoryStale && <p role="status" className="ui-status mb-4 bg-warn-soft text-warn">
          Güncel geçmiş dosyası okunamadı. Son doğrulanmış sonuçlar gösteriliyor.
        </p>}
        <Suspense fallback={<LoadingState />}>
          {metaError && item && item.to !== '/hakkinda' && !(previewPage && item.to === '/')
            ? <ErrorState error={metaError} onRetry={retryMeta} />
            : <Outlet />}
        </Suspense>
      </main>
      <footer className="border-t border-border bg-surface">
        <div className="site-container flex flex-wrap items-center justify-between gap-x-8 gap-y-4 py-6 text-sm text-muted">
          <p>Bağımsız enflasyon araştırması. Resmî TÜFE yayını değildir.</p>
          <nav aria-label="Alt gezinme" className="flex flex-wrap gap-x-4 gap-y-2">
            <Link className="footer-link" to="/kaynaklar">Veri Kaynakları</Link>
            <Link className="footer-link" to="/hakkinda">Metodoloji ve Hakkımızda</Link>
          </nav>
        </div>
      </footer>
    </div>
  )
}

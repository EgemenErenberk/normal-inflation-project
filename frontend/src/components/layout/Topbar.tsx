import { useRef, useState, type FormEvent } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { Menu, Search, X } from 'lucide-react'
import { findNavItem } from '@/config/navigation'
import { DATE_RANGE_PRESETS, PRESET_DESCRIPTIONS, useDateRange } from '@/context/DateRangeContext'
import { formatDateTime, formatPeriod } from '@/lib/format'
import { SegmentedControl } from '@/components/ui/Controls'
import { Logo } from './Logo'
import { SiteNavigation } from './SiteNavigation'

export function Topbar() {
  const location = useLocation()
  const navigate = useNavigate()
  const [menuLocation, setMenuLocation] = useState<string | null>(null)
  const menuOpen = menuLocation === location.key
  const menuToggle = useRef<HTMLButtonElement>(null)
  const [query, setQuery] = useState('')
  const { preset, setPreset, range, meta, previewPage } = useDateRange()
  const page = findNavItem(location.pathname)
  const technical = new URLSearchParams(location.search).get('gorunum') === 'teknik'
  const ownControls = previewPage && (page?.to === '/' || (!technical &&
    (page?.to === '/kategoriler' || page?.to === '/arastirma')))
  const lastIngestion = previewPage ? meta?.lastSuccessfulIngestion : meta?.lastUpdated
  const periodOptions = DATE_RANGE_PRESETS.filter((p) => !previewPage || p.value !== 'ALL')
    .map((p) => ({ value: p.value, label: p.label, title: PRESET_DESCRIPTIONS[p.value] }))

  function closeMenu() {
    setMenuLocation(null)
    menuToggle.current?.focus()
  }

  function submitSearch(event: FormEvent) {
    event.preventDefault()
    const q = query.trim()
    navigate(q ? `/fiyatlar?q=${encodeURIComponent(q)}` : '/fiyatlar')
  }

  return (
    <>
      <header className="border-b border-border bg-surface" onKeyDown={(event) => {
        if (event.key === 'Escape' && menuOpen) closeMenu()
      }}>
        <div className="site-container flex min-h-16 items-center justify-between gap-4">
          <Logo />
          <div className="hidden xl:block"><SiteNavigation /></div>
          <button
            ref={menuToggle}
            type="button"
            className="ui-button gap-2 xl:hidden"
            aria-expanded={menuOpen}
            aria-controls="mobile-navigation"
            onClick={() => setMenuLocation(menuOpen ? null : location.key)}
          >
            {menuOpen ? <X size={18} aria-hidden="true" /> : <Menu size={18} aria-hidden="true" />}
            Menü
          </button>
        </div>
        <div id="mobile-navigation" hidden={!menuOpen} className="border-t border-border xl:hidden">
          <div className="site-container py-3"><SiteNavigation mobile onNavigate={closeMenu} /></div>
        </div>
      </header>

      {page && page.to !== '/hakkinda' && page.to !== '/kesfet' && page.to !== '/kaynaklar' && !ownControls &&
        <section aria-label="Sayfa ve dönem seçenekleri" className="border-b border-border bg-surface-muted">
        <div className="site-container flex flex-wrap items-center justify-between gap-x-8 gap-y-3 py-4">
          <div>
            <h1 className="text-lg font-semibold tracking-tight text-navy">
              {page.label}
            </h1>
            <p className="mt-0.5 text-xs text-muted">
              {lastIngestion ? `Son veri alımı · ${formatDateTime(lastIngestion)}` : 'Veri alımı zamanı bilinmiyor.'}
            </p>
          </div>

          <div className="flex min-w-0 flex-wrap items-center gap-3">
            <form role="search" onSubmit={submitSearch} className="relative hidden md:block">
              <label htmlFor="global-search" className="sr-only">Ürün ID veya COICOP kodu ara</label>
              <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted" aria-hidden="true" />
              <input
                id="global-search"
                type="search"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter' && (event.nativeEvent.isComposing || event.keyCode === 229)) {
                    event.preventDefault()
                  }
                }}
                placeholder="Ürün ID, COICOP kodu…"
                className="ui-field w-56 pl-9"
              />
            </form>
            <SegmentedControl label="Tarih aralığı" value={preset} onChange={setPreset} options={periodOptions} />
            {range && <span className="num text-xs text-muted sm:hidden">
              {formatPeriod(range.start)} – {formatPeriod(range.end)}
            </span>}
          </div>
        </div>
      </section>}
    </>
  )
}

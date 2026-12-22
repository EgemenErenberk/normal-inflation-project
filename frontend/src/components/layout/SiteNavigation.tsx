import { NavLink, useSearchParams } from 'react-router-dom'
import { NAV_ITEMS } from '@/config/navigation'
import { explorerUrl, publicationMonth } from '@/services/explorerPresentation'

export function SiteNavigation({ onNavigate, mobile = false }: { onNavigate?: () => void; mobile?: boolean }) {
  const [params] = useSearchParams()
  const period = params.get('ay') ?? ''
  return (
    <nav aria-label="Ana gezinme">
      <ul className={mobile ? 'grid gap-1' : 'flex items-center gap-1'}>
        {NAV_ITEMS.map(({ to, label }) => (
          <li key={to}>
            <NavLink
              to={to === '/kesfet' && publicationMonth.test(period) ? explorerUrl(undefined, period) : to}
              end={to === '/'}
              onClick={onNavigate}
              className="site-link"
            >
              {label}
            </NavLink>
          </li>
        ))}
      </ul>
    </nav>
  )
}

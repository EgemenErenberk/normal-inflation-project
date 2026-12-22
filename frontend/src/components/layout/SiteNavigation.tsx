import { NavLink } from 'react-router-dom'
import { NAV_ITEMS } from '@/config/navigation'

export function SiteNavigation({ onNavigate, mobile = false }: { onNavigate?: () => void; mobile?: boolean }) {
  return (
    <nav aria-label="Ana gezinme">
      <ul className={mobile ? 'grid gap-1' : 'flex items-center gap-1'}>
        {NAV_ITEMS.map(({ to, label }) => (
          <li key={to}>
            <NavLink
              to={to}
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

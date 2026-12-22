import { Link } from 'react-router-dom'

export function Logo() {
  return (
    <Link to="/" className="inline-flex shrink-0 items-center gap-2.5 rounded-sm">
      <svg viewBox="0 0 32 32" className="size-8 rounded-md bg-navy text-white" aria-hidden="true">
        <path d="M7 22l6-6 4 4 8-9" fill="none" stroke="currentColor" strokeWidth="2"
          strokeLinecap="round" strokeLinejoin="round" />
      </svg>
      <span className="text-lg font-semibold tracking-tight text-navy">Enflasyon Analizi</span>
    </Link>
  )
}

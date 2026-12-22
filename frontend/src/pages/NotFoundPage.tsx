import { Link } from 'react-router-dom'
import { Card } from '@/components/ui/Card'

export function NotFoundPage() {
  return (
    <Card className="flex flex-col items-center gap-3 px-6 py-16 text-center">
      <p className="num text-4xl font-semibold text-navy">404</p>
      <h1 className="text-sm text-muted">Sayfa bulunamadı</h1>
      <Link to="/" className="rounded-lg bg-navy px-4 py-2 text-sm font-medium text-white hover:bg-navy-soft">
        Ana sayfaya dön
      </Link>
    </Card>
  )
}

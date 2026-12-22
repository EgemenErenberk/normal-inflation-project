import { useState } from 'react'
import type { DateRange } from '@/types'
import { formatPeriod } from '@/lib/format'
import type { ResearchMonth } from '@/services/preliminaryInflation'
import type { PublicationStamp } from '@/services/technicalPublication'
import { selectResearchSeries } from '@/services/headlineChart'
import { headlineLevelReason } from '@/services/previewPresentation'
import { HeadlineSeriesChart } from '@/components/charts/HeadlineSeriesChart'
import { Card, CardHeader } from '@/components/ui/Card'
import { EmptyState } from '@/components/ui/States'
import { HeadlineIndex } from './HeadlineIndex'
import { PeriodInflation } from './PeriodInflation'

export function ResearchIndexPanel({ range, month = range.end, months, stamp, refresh }: {
  range: DateRange; month?: string; months: ResearchMonth[]; stamp: PublicationStamp; refresh: () => void
}) {
  const [role, setRole] = useState<'primary' | 'alternative'>('primary')
  const method = role === 'primary' ? 'jevons' : 'root_mean_square'
  const methodLabel = role === 'primary' ? 'Jevons' : 'RMS · deneysel'
  const data = selectResearchSeries(months, role)
  const selected = data?.find((point) => point.period === month)
  const base = data?.find((point) => point.base_period)?.base_period
  const visible = data?.some((point) => point.level !== null)
  const end = data?.[data.length - 1]
  return <section aria-label="Araştırma endeksi" className="space-y-3">
    <div className="grid gap-3 md:grid-cols-2">
      <HeadlineIndex month={month} data={selected} methodLabel={methodLabel} />
      <PeriodInflation range={{ ...range, end: month }} method={method} stamp={stamp} refresh={refresh} />
    </div>
    <Card>
      <CardHeader title="Öncü araştırma endeksi gelişimi"
        description={base ? `Baz dönem ${formatPeriod(base, 'long')} = 100` : undefined} />
      <div className="px-4 pb-3">
        <label className="text-xs text-muted">Endeks yöntemi{' '}
          <select value={role} onChange={(event) => setRole(event.target.value === 'alternative' ? 'alternative' : 'primary')}>
            <option value="primary">Jevons · birincil</option>
            <option value="alternative">RMS · deneysel</option>
          </select>
        </label>
      </div>
      {!visible ? <EmptyState title="Seçilen aralıkta endeks seviyesi yok" description={headlineLevelReason(end?.reason ?? null)} />
        : <div className="space-y-2 px-3 pb-4 sm:px-5">
          <HeadlineSeriesChart points={data} methodLabel={methodLabel} />
          {data.some((point) => point.level === null) &&
            <p className="text-xs text-muted">Eksik veya doğrulanmamış dönemler grafikte boş bırakılır.</p>}
          {data.some((point) => point.status === 'provisional') &&
            <p className="text-xs text-muted">Kesikli bölüm geçicidir. Dönem tamamlandığında endeks seviyesi değişebilir.</p>}
        </div>}
    </Card>
  </section>
}

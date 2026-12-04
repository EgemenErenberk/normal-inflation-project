import type { InflationCoverage } from '@/types'
import { formatPercent, formatPeriod } from '@/lib/format'

export function CoverageDetails({ coverage }: { coverage: InflationCoverage }) {
  return (
    <div className="space-y-1 rounded-lg bg-surface-muted p-3 text-xs text-muted ring-1 ring-inset ring-border">
      <p>
        Baz dönem {coverage.basePeriod ? formatPeriod(coverage.basePeriod, 'long') : '—'}
        {coverage.period && <> · {formatPeriod(coverage.period, 'long')}</>}
        {' · '}Kapsanan TÜİK ağırlığı <strong>{formatPercent(coverage.weight)}</strong>
      </p>
      {coverage.missingGroups.length > 0 && (
        <p>Genel endeks için tam kapsamı olmayan gruplar · {coverage.missingGroups.join(', ')}</p>
      )}
      {!coverage.period && <p>Seçilen tarih aralığında hesaplama sonucu bulunmuyor.</p>}
    </div>
  )
}

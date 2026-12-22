import type { InflationCoverage } from '@/types'
import { formatDate, formatNumber, formatPercent, formatPeriod } from '@/lib/format'
import type { PreliminaryComparison } from '@/services/preliminaryInflation'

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

export function PreliminaryCoverageDetails({ comparison }: { comparison: PreliminaryComparison }) {
  const audit = comparison.source_audit
  const failedGroups = Object.keys(comparison.source_failures)
  return (
    <details className="space-y-2 rounded-lg bg-surface-muted p-3 text-xs text-muted ring-1 ring-inset ring-border">
      <summary className="cursor-pointer font-medium text-navy">Ortak sepet kapsamı ayrıntıları</summary>
      {comparison.observed_through && <p>Son fiyat gözlemi · {formatDate(comparison.observed_through)}</p>}
      {comparison.engine_month_complete === false && <p>Motorun ay sonu tamamlanma bekleme süresi bu hesapta dolmadı.</p>}
      {audit && (
        <p>
          Ay sonuna ulaşan kaynak {formatNumber(audit.sources_at_month_end)}
          {' · '}Erken biten günlük kaynak {formatNumber(audit.early_daily_sources)}
          {' · '}Durumu belirsiz kaynak {formatNumber(audit.uncertain_sources)}
        </p>
      )}
      {failedGroups.length > 0 && <p>Sorgusu tamamlanamayan gruplar · {failedGroups.join(', ')}</p>}
      {comparison.excluded_items !== null && <p>Ortak sepet dışında kalan kalem · {formatNumber(comparison.excluded_items)}</p>}
      {comparison.missing_groups.length > 0 && (
        <ul aria-label="Ana gruplara göre eksik toplam sepet ağırlığı" className="flex flex-wrap gap-x-4 gap-y-1">
          {comparison.missing_groups.map((group) => (
            <li key={group.code}>{group.code} · {formatNumber(group.missing_weight_pct, 2)} yüzde puan</li>
          ))}
        </ul>
      )}
    </details>
  )
}

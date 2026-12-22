import { useState } from 'react'
import { ArrowDownRight, ArrowUpRight } from 'lucide-react'
import { Link } from 'react-router-dom'
import useSWR from 'swr'
import { ErrorState, LoadingState } from '@/components/ui/States'
import { formatPoints } from '@/lib/format'
import { explorerApi, type CoicopLevel, type ExplorerNode } from '@/services/explorerApi'
import { explorerUrl, matchesRevision } from '@/services/explorerPresentation'
import { ExplorerStale } from './ExplorerResults'

const levels: { value: CoicopLevel; label: string }[] = [
  { value: 7, label: 'Tüketim kalemleri' }, { value: 2, label: 'Ana kategoriler' },
  { value: 3, label: 'Gruplar' }, { value: 4, label: 'Sınıflar' }, { value: 5, label: 'Alt sınıflar' },
]

export function ExplorerRankings({ period, digest, refresh }: { period: string; digest: string | null; refresh: () => void }) {
  const [level, setLevel] = useState<CoicopLevel>(7)
  const results = useSWR(['explorer-rankings', period, digest, level], () => explorerApi.rankings(period, level))
  const ranking = results.data?.data
  const matching = ranking?.period === period && matchesRevision([...ranking.positive, ...ranking.negative], period, digest)
  return <section className="rounded-xl border border-border bg-surface px-5 py-5 sm:p-7">
    <div className="flex flex-wrap items-start justify-between gap-4">
      <div>
        <h2 className="text-xl font-semibold tracking-tight">Genel enflasyona en büyük katkılar</h2>
        <p className="mt-2 max-w-xl text-sm leading-relaxed text-muted">
          Aylık değişim, fiyatın ne kadar değiştiğini gösterir. Yüzde puan cinsinden katkı,
          fiyat değişiminin sepetteki ağırlığıyla birlikte genel Jevons sonucuna etkisini ölçer.
        </p>
      </div>
      <label className="flex flex-col gap-1 text-xs text-muted">Sıralama düzeyi
        <select className="ui-field" value={level} onChange={(event) => setLevel(Number(event.target.value) as CoicopLevel)}>
          {levels.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
        </select>
      </label>
    </div>
    {results.error ? <ErrorState error={results.error} onRetry={() => void results.mutate()} />
      : !ranking ? <LoadingState />
        : !matching ? <ErrorState error={new Error('Katkı sıralaması seçili yayınla eşleşmiyor.')}
          onRetry={() => { refresh(); void results.mutate() }} />
          : <div className="mt-4 space-y-3">
            <ExplorerStale stale={results.data?.stale ?? false} />
            {ranking.contribution_unavailable_reason ? <p className="text-sm text-muted">Bu ay ve düzey için doğrulanmış katkı sıralaması yok.</p>
              : <div className="grid gap-5 md:grid-cols-2">
                <RankingList rows={ranking.positive} period={period} positive />
                <RankingList rows={ranking.negative} period={period} positive={false} />
              </div>}
          </div>}
  </section>
}

function RankingList({ rows, period, positive }: { rows: ExplorerNode[]; period: string; positive: boolean }) {
  const Icon = positive ? ArrowUpRight : ArrowDownRight
  const color = positive ? 'text-up' : 'text-down'
  return <div className="min-w-0">
    <h3 className="flex items-center gap-2 text-sm font-semibold">
      <Icon className={color} size={17} aria-hidden="true" />{positive ? 'Yukarı çekenler' : 'Aşağı çekenler'}
    </h3>
    {rows.length ? <ol className="mt-2 divide-y divide-border border-t border-border">
      {rows.map((row) => <li key={row.code}>
        <Link to={explorerUrl(row.code, period)}
          className="flex items-start justify-between gap-3 py-2.5 text-sm hover:bg-surface-muted">
          <span className="min-w-0 break-words">{row.name_tr}</span>
          <span className={`num shrink-0 font-semibold ${color}`}>{formatPoints(row.contribution_pp, 3)}</span>
        </Link>
      </li>)}
    </ol> : <p className="mt-2 text-sm text-muted">Bu yönde katkı bulunmuyor.</p>}
  </div>
}

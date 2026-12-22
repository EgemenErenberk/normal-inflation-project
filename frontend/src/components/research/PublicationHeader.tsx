import type { ReactNode } from 'react'
import { formatDate, formatPeriod } from '@/lib/format'
import { EmptyState, ErrorState, LoadingState } from '@/components/ui/States'
import { ExplorerStale } from '@/components/explorer/ExplorerResults'
import type { usePublicationMonth } from '@/hooks/usePublicationMonth'

type Selection = ReturnType<typeof usePublicationMonth>

export function PublicationHeader({ title, description, selection, actions }: {
  title: string; description: string; selection: Selection; actions?: ReactNode
}) {
  const row = selection.selected?.revision
  return <>
    <header className="flex flex-wrap items-end justify-between gap-4 rounded-2xl border border-border bg-surface-muted px-5 py-6 sm:px-8 sm:py-8">
      <div className="min-w-0 max-w-2xl">
        <h1 className="break-words text-3xl leading-tight font-semibold tracking-tight text-navy sm:text-4xl">{title}</h1>
        <p className="mt-2 text-sm leading-relaxed text-muted">{description}</p>
        {row && <p className="mt-3 text-xs text-muted">
          {row.headline_closed === true ? 'Kapanmış dönem' : row.headline_closed === false ? 'Geçici yayın' : 'Kapanış durumu bilinmiyor'}
          {' · '}Veri kesimi {formatDate(row.provenance.observation_cutoff)}
        </p>}
      </div>
      <div className="flex min-w-0 flex-wrap items-end gap-3">
        <label className="flex flex-col gap-1 text-xs font-medium text-muted">Yayın ayı
          <select className="ui-field" value={selection.period} disabled={!selection.options.length}
            onChange={(event) => selection.setMonth(event.target.value)}>
            {!selection.options.length && <option value="">Yayın ayı yok</option>}
            {selection.options.map((month) => <option key={month} value={month}>{formatPeriod(month, 'long')}</option>)}
          </select>
        </label>
        {actions}
      </div>
    </header>
    <ExplorerStale stale={selection.stale} />
    {selection.invalid && <p role="status" className="ui-status bg-warn-soft text-warn">Geçersiz yayın ayı. Son erişilebilir ay seçildi.</p>}
  </>
}

export function PublicationState({ selection, children }: { selection: Selection; children: ReactNode }) {
  if (selection.history.error && !selection.period) {
    return <ErrorState error={selection.history.error} onRetry={() => void selection.history.mutate()} />
  }
  if (selection.revision.error) return <ErrorState error={selection.revision.error} onRetry={() => void selection.revision.mutate()} />
  if ((!selection.period && selection.history.data === undefined) || (selection.period && !selection.revision.data)) {
    return <LoadingState />
  }
  if (!selection.selected) return <EmptyState title="Bu ay için yayımlanmış karşılaştırma bulunmuyor" />
  return children
}

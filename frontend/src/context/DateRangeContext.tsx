import { createContext, useContext, useMemo, useState, type ReactNode } from 'react'
import useSWR from 'swr'
import { useLocation } from 'react-router-dom'
import { api } from '@/services'
import { addMonths } from '@/lib/utils'
import type { DateRange, DateRangePreset, PlatformMeta } from '@/types'
import { isExplorerPage, isPreliminaryPage } from '@/config/env'
import { getPreliminaryMeta, getPreviewHistoryMeta } from '@/services/preliminaryInflation'
import { previewChartStart } from '@/services/previewPeriods'

export const DATE_RANGE_PRESETS: { value: DateRangePreset; label: string; months: number | null }[] = [
  { value: '3M', label: '3 Ay', months: 3 },
  { value: '6M', label: '6 Ay', months: 6 },
  { value: '1Y', label: '1 Yıl', months: 12 },
  { value: '2Y', label: '2 Yıl', months: 24 },
  { value: '3Y', label: '3 Yıl', months: 36 },
  { value: 'ALL', label: 'Tümü', months: null },
]

export const PRESET_DESCRIPTIONS: Record<DateRangePreset, string> = {
  '3M': 'Son 3 ay',
  '6M': 'Son 6 ay',
  '1Y': 'Son 12 ay',
  '2Y': 'Son 24 ay',
  '3Y': 'Son 36 ay',
  ALL: 'Tüm dönem',
}

interface DateRangeContextValue {
  preset: DateRangePreset
  setPreset: (preset: DateRangePreset) => void
  range: DateRange | null
  meta: PlatformMeta | undefined
  metaError: unknown
  previewUnavailable: boolean
  previewPage: boolean
  previewHistoryStale: boolean
  retryMeta: () => void
}

const DateRangeContext = createContext<DateRangeContextValue | null>(null)

function resolveRange(preset: DateRangePreset, meta: PlatformMeta): DateRange {
  const def = DATE_RANGE_PRESETS.find((p) => p.value === preset)!
  const end = meta.dataThrough
  let start = def.months ? addMonths(end, -(def.months - 1)) : meta.firstPeriod
  if (start < meta.firstPeriod) start = meta.firstPeriod
  return { preset, start, end }
}

export function DateRangeProvider({ children }: { children: ReactNode }) {
  const [marketPreset, setMarketPreset] = useState<DateRangePreset>('1Y')
  const [previewPreset, setPreviewPreset] = useState<DateRangePreset>('3M')
  const { pathname } = useLocation()
  const { data: meta, error: metaError, mutate } = useSWR(isExplorerPage(pathname) ? null : 'meta', () => api.getMeta(), {
    shouldRetryOnError: false,
  })
  const previewPage = isPreliminaryPage(pathname)
  const preview = useSWR(previewPage ? 'preview-meta' : null, getPreliminaryMeta)
  const history = useSWR(previewPage ? 'preview-history-meta' : null, getPreviewHistoryMeta)
  const previewInfo = preview.data
  const previewEnd = history.data ? history.data.last : previewInfo?.observation_cutoff.slice(0, 7)
  const preset = previewPage ? previewPreset : marketPreset

  const value = useMemo<DateRangeContextValue>(
    () => ({
      preset,
      setPreset: previewPage ? setPreviewPreset : setMarketPreset,
      range: previewPage
        ? previewEnd ? { preset, start: previewChartStart(previewEnd, preset), end: previewEnd } : null
        : meta ? resolveRange(preset, meta) : null,
      meta,
      metaError: previewPage ? history.error ?? (history.data ? undefined : preview.error) : metaError,
      previewUnavailable: previewPage && (history.data ? history.data.last === null
        : previewInfo === null && history.data === null),
      previewPage,
      previewHistoryStale: previewPage && history.data?.history_status === 'stale',
      retryMeta: () => {
        if (previewPage) { void preview.mutate(); void history.mutate() }
        else void mutate()
      },
    }),
    [preset, meta, metaError, mutate, previewInfo, preview.error, preview.mutate, previewPage,
      previewEnd, history.data, history.error, history.mutate],
  )

  return <DateRangeContext.Provider value={value}>{children}</DateRangeContext.Provider>
}

export function useDateRange() {
  const ctx = useContext(DateRangeContext)
  if (!ctx) throw new Error('useDateRange must be used inside DateRangeProvider')
  return ctx
}

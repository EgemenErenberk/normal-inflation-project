import { createContext, useContext, useMemo, useState, type ReactNode } from 'react'
import useSWR from 'swr'
import { useLocation } from 'react-router-dom'
import { api } from '@/services'
import { addMonths } from '@/lib/utils'
import type { DateRange, DateRangePreset, PlatformMeta } from '@/types'
import { isPreliminaryPage } from '@/config/env'
import { getPreliminaryMeta } from '@/services/preliminaryInflation'

export const DATE_RANGE_PRESETS: { value: DateRangePreset; label: string; months: number | null }[] = [
  { value: '6M', label: '6A', months: 6 },
  { value: '1Y', label: '1Y', months: 12 },
  { value: '2Y', label: '2Y', months: 24 },
  { value: '3Y', label: '3Y', months: 36 },
  { value: 'ALL', label: 'Tümü', months: null },
]

export const PRESET_DESCRIPTIONS: Record<DateRangePreset, string> = {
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
  const [preset, setPreset] = useState<DateRangePreset>('1Y')
  const { data: meta, error: metaError, mutate } = useSWR('meta', () => api.getMeta(), {
    shouldRetryOnError: false,
  })
  const previewPage = isPreliminaryPage(useLocation().pathname)
  const preview = useSWR(previewPage ? 'preview-meta' : null, getPreliminaryMeta)
  const previewInfo = preview.data

  const value = useMemo<DateRangeContextValue>(
    () => ({
      preset,
      setPreset,
      range: previewInfo ? resolveRange(preset, {
        isDemo: false, lastUpdated: meta?.lastUpdated ?? '',
        firstPeriod: previewInfo.observation_start.slice(0, 7),
        dataThrough: previewInfo.observation_cutoff.slice(0, 7),
      }) : meta ? resolveRange(preset, meta) : null,
      meta,
      metaError: previewPage ? preview.error : metaError,
      previewUnavailable: previewPage && previewInfo === null,
      retryMeta: () => { void (previewPage ? preview.mutate() : mutate()) },
    }),
    [preset, meta, metaError, mutate, previewInfo, preview.error, preview.mutate, previewPage],
  )

  return <DateRangeContext.Provider value={value}>{children}</DateRangeContext.Provider>
}

export function useDateRange() {
  const ctx = useContext(DateRangeContext)
  if (!ctx) throw new Error('useDateRange must be used inside DateRangeProvider')
  return ctx
}

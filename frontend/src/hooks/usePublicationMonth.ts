import useSWR from 'swr'
import { useSearchParams } from 'react-router-dom'
import { explorerApi } from '@/services/explorerApi'
import { publicationMonth } from '@/services/explorerPresentation'
import { getPreviewHistoryMeta } from '@/services/preliminaryInflation'

export function usePublicationMonth() {
  const [params, setParams] = useSearchParams()
  const history = useSWR('preview-history-meta', getPreviewHistoryMeta)
  const requested = params.get('ay')
  const valid = !!requested && publicationMonth.test(requested) && !requested.startsWith('0000')
  const period = (valid ? requested : history.data?.last) ?? ''
  const revision = useSWR(period ? ['explorer-revision', period] : null, () => explorerApi.revision(period))
  const selected = revision.data?.data.find((entry) => entry.period === period)
  const options = [...new Set([...(history.data?.available_months ?? []), ...(period ? [period] : [])])].sort().reverse()
  return {
    period, options, selected, revision, history, invalid: !!requested && !valid,
    stale: !!revision.data?.stale && history.data?.history_status !== 'stale',
    setMonth(month: string) {
      const next = new URLSearchParams(params)
      next.set('ay', month)
      setParams(next)
    },
  }
}

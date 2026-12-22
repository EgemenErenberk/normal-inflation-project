import { apiGetPublication } from './apiClient'
import type { ExplorerRevision } from './explorerApi'

type Window = { start: string; end: string }
export interface PublicationStamp extends Window {
  signature: string
}

const changed = () => new Error('Teknik sonuçlar aynı yayın revizyonuyla eşleşmiyor. Yayını yeniden yükleyin.')
const fingerprint = (rows: ExplorerRevision[]) => rows.map(({ period, revision }) =>
  `${period}:${revision.digest}`).sort().join('|')

export async function fencedPublication<T>(
  window: Window,
  load: (observe: (headers: Headers) => void) => Promise<T>,
  expected?: PublicationStamp,
) {
  const { start, end } = window
  const before = await apiGetPublication<ExplorerRevision[]>('/preview/history/revisions', { start, end })
  const signature = fingerprint(before.data)
  if ((before.status !== 'current' && before.status !== 'stale') ||
      (expected && signature !== expected.signature)) throw changed()

  const statuses: (string | null)[] = []
  const data = await load((headers) => statuses.push(headers.get('X-Inflation-History-Status')))
  const after = await apiGetPublication<ExplorerRevision[]>('/preview/history/revisions', { start, end })
  if (fingerprint(after.data) !== signature || after.status !== before.status ||
      statuses.some((status) => status !== before.status)) throw changed()

  return { data, stamp: { start, end, signature }, stale: before.stale,
    revisions: before.data.map(({ period, revision }) => ({ period, digest: revision.digest })) }
}

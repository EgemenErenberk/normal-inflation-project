import { env } from '@/config/env'

export class ApiError extends Error {
  status: number

  constructor(message: string, status: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

type QueryValue = string | number | boolean | undefined | null

function buildUrl(path: string, query?: Record<string, QueryValue>) {
  const base = env.apiBaseUrl.replace(/\/$/, '')
  const url = new URL(`${base}${path}`, window.location.origin)
  if (query) {
    for (const [key, value] of Object.entries(query)) {
      if (value !== undefined && value !== null && value !== '') {
        url.searchParams.set(key, String(value))
      }
    }
  }
  return url.toString()
}

export async function apiGet<T>(path: string, query?: Record<string, QueryValue>,
                                onHeaders?: (headers: Headers) => void): Promise<T> {
  let response: Response
  try {
    response = await fetch(buildUrl(path, query), {
      headers: { Accept: 'application/json' },
      signal: AbortSignal.timeout(45_000),
    })
  } catch {
    throw new ApiError('Veri servisine ulaşılamadı.', 0)
  }
  if (!response.ok) {
    let detail = response.status >= 500 ? 'Veri servisi şu anda kullanılamıyor.' : 'İstek başarısız oldu.'
    try {
      const body = (await response.json()) as { detail?: string }
      if (body.detail) detail = body.detail
    } catch {
      // Non-JSON error body; keep status text.
    }
    throw new ApiError(detail || 'İstek başarısız oldu', response.status)
  }
  onHeaders?.(response.headers)
  return (await response.json()) as T
}

export async function apiGetPublication<T>(path: string, query: Record<string, QueryValue>) {
  let status: string | null = null
  const data = await apiGet<T>(path, query, (headers) => {
    status = headers.get('X-Inflation-History-Status')
  })
  return { data, status, stale: status === 'stale' }
}

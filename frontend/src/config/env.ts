/**
 * Central runtime configuration.
 *
 * VITE_API_BASE_URL  – FastAPI base URL, e.g. http://localhost:8000/api/v1
 * VITE_USE_MOCK_DATA – "true" to opt into demo data.
 */
export const env = {
  apiBaseUrl: (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? '/api/v1',
  useMockData: import.meta.env.VITE_USE_MOCK_DATA === 'true',
  preliminaryDashboard: import.meta.env.VITE_PRELIMINARY_DASHBOARD === 'true'
    && import.meta.env.VITE_USE_MOCK_DATA !== 'true',
  mockLatencyMs: 350,
} as const

export const isPreliminaryPage = (path: string) => env.preliminaryDashboard
  && (path === '/' || path === '/arastirma' || path === '/kategoriler' || path.startsWith('/kategoriler/'))

export const isExplorerPage = (path: string) => env.preliminaryDashboard
  && (path === '/kesfet' || path.startsWith('/kesfet/'))

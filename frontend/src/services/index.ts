import { httpApi } from './httpApi'
import type { InflationApi } from './types'

/** Build-time flag: compared directly with import.meta.env so real-API builds drop the mock branch. */
export const isUsingMockData = import.meta.env.VITE_USE_MOCK_DATA === 'true'

/**
 * The mock layer (src/mocks) is loaded on first use, and only in mock mode,
 * so production builds with VITE_USE_MOCK_DATA=false do not ship demo data (FE-13).
 */
function lazyMockApi(): InflationApi {
  const load = () => import('./mockApi').then((module) => module.mockApi)
  return new Proxy({} as InflationApi, {
    get: (_target, name) =>
      (...args: unknown[]) =>
        load().then((mock) => (mock[name as keyof InflationApi] as (...a: unknown[]) => unknown)(...args)),
  })
}

export const api: InflationApi = isUsingMockData ? lazyMockApi() : httpApi

export { ApiError } from './apiClient'
export type { InflationApi } from './types'

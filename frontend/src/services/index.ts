import { env } from '@/config/env'
import { httpApi } from './httpApi'
import type { InflationApi } from './types'
import type { CoicopCategory } from '@/types'

export let api: InflationApi = httpApi
export let demoCategories: CoicopCategory[] = []
export const isUsingMockData = env.useMockData

export async function initializeDemoApi() {
  const [{ mockApi }, { COICOP_CATEGORIES }] = await Promise.all([
    import('./mockApi'),
    import('@/mocks/categories'),
  ])
  api = mockApi
  demoCategories = COICOP_CATEGORIES
}

export { ApiError } from './apiClient'
export type { InflationApi } from './types'

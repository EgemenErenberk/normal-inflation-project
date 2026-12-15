import { apiGet } from './apiClient'
import type { InflationApi } from './types'
import { getLiveCategories, getLiveCategory, getLiveSummary, getLiveTrend, readCategoryReference } from './liveInflation'

/**
 * FastAPI implementation. Endpoint paths are the agreed contract;
 * adjust here only if the backend routes differ.
 */
export const httpApi: InflationApi = {
  getMeta: () => apiGet('/meta'),
  getSummary: getLiveSummary,
  getTrend: getLiveTrend,
  getCategories: getLiveCategories,
  getCategory: getLiveCategory,
  getRetailers: () => apiGet('/retailers'),
  getCities: () => apiGet('/cities'),
  getPrices: ({ range, retailerId, categoryCode, city, search, limit, offset }) =>
    apiGet('/prices', {
      start: range.start,
      end: range.end,
      retailer_id: retailerId,
      category: categoryCode,
      city,
      q: search,
      limit,
      offset,
    }),
  getProductHistory: (productId, range) =>
    apiGet(`/products/${encodeURIComponent(productId)}/history`, { start: range.start, end: range.end }),
  getDataSources: () => apiGet('/sources'),
  getCategoryReference: () => readCategoryReference(),
}

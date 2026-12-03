# Frontend mock inventory (FE-02)

- **Branch:** `backend-development`, commit `56f09d1`, folder `frontend/`
- **Date:** 2026-12-03 · **Author:** Lucas Fovet (frontend owner) · **To review with:** Alperen (API), for PM-03
- **Goal:** for every piece of mock data, which screen uses it and which endpoint will replace it (acceptance: a target endpoint for every mock).

## 1. How mock data reach the screens

All pages read data through hooks in `src/hooks/useInflationData.ts`. Each hook calls one function of the `InflationApi` interface (`src/services/types.ts`). `src/services/index.ts` picks the implementation:
- `mockApi.ts` (default, or `VITE_USE_MOCK_DATA` not `false`): builds the answers from the 4 files in `src/mocks/`;
- `httpApi.ts`: calls FastAPI at `VITE_API_BASE_URL` (default `/api/v1`).

So replacing the mocks means: the 11 functions below must each have a working endpoint with the same response shape, plus **one direct import of a mock file** that bypasses this layer.

Mock files: `mocks/inflation.ts` (headline series since 2021-01, last update, tracked product count), `mocks/categories.ts` (13 COICOP divisions, illustrative weights, subgroups, series), `mocks/products.ts` (10 retailers, 8 cities, 31 product seeds → 66 product panels), `mocks/sources.ts` (8 data sources).

## 2. Mock → endpoint table

Status: ✅ endpoint exists with the same shape · ⚠️ exists, but something to fix · ❌ missing in the backend.

| # | `InflationApi` function → hook | Mock source | Used by | Called today by `httpApi.ts` | Backend today | Target endpoint (proposal for PM-03) | Status |
|---|---|---|---|---|---|---|---|
| 1 | `getMeta` → `DateRangeContext` | `mocks/inflation.ts` (`LAST_UPDATED`, `DATA_THROUGH`, `FIRST_ANNUAL_PERIOD`), `isDemo: true` | Every page (date range), Topbar, Sidebar | `GET /meta` | `GET /meta` → `PlatformMetaOut`, same fields | `GET /api/v1/meta` | ⚠️ meaning of `lastUpdated` to define (audit P2-6) |
| 2 | `getSummary` → `useSummary` | `mocks/inflation.ts` (headline series, `TRACKED_PRODUCT_COUNT`) | Dashboard `KpiCards`, `CategoryOverview` (headline line), `CategoriesPage` | `GET /inflation/summary?start&end` | none | `GET /api/v1/overview?start&end` (API-12) | ❌ |
| 3 | `getTrend` → `useTrend` | `mocks/inflation.ts` (`headlineSeries`) | Dashboard `TrendSection`, `CategoriesPage` (headline line in the comparison chart) | `GET /inflation/trend?start&end` | none | `GET /api/v1/inflation?start&end` (API-11, headline when no category) | ❌ |
| 4 | `getCategories` → `useCategories` | `mocks/categories.ts` | Dashboard `CategoryOverview`, `ContributionPanel`, `CategoriesPage` (bar chart) | `GET /categories?start&end` | none | `GET /api/v1/overview?start&end` (groups block, API-12: "main group breakdown") | ❌ |
| 5 | `getCategory(code)` → `useCategory` | `mocks/categories.ts` (`categorySeries`, `getSubcategories`) | `CategoriesPage` (detail panel, subgroups) | `GET /categories/{code}?start&end` | none | `GET /api/v1/inflation?category={code}&start&end` (series + subgroups) | ❌ |
| 6 | `getRetailers` → `useRetailers` | `mocks/products.ts` (`RETAILERS`) | `PricesPage` (store filter) | `GET /retailers` | `GET /retailers` → `RetailerOut`, same fields | `GET /api/v1/retailers` | ✅ |
| 7 | `getCities` → `useCities` | `mocks/products.ts` (`CITIES`) | **No screen** (hook exists, no city filter in the UI) | `GET /cities` | `GET /cities` → `list[str]` | `GET /api/v1/cities` | ✅ (unused) |
| 8 | `getPrices` → `usePrices` | `mocks/products.ts` (`PRODUCT_PANELS`) | `PricesPage` (table) | `GET /prices?start&end&retailer_id&category&city&q` | `GET /prices`, same params and fields, `limit` 200 (max 500) | `GET /api/v1/prices` + `limit`, `offset`, total count (API-09: "paginated") | ⚠️ pagination (audit P2-5), meaning of `change` (P2-4) |
| 9 | `getProductHistory(id)` → `useProductHistory` | `mocks/products.ts` | `PricesPage` (history drawer and chart) | `GET /products/{id}/history?start&end` | same path and fields | `GET /api/v1/products/{id}/history` | ✅ |
| 10 | `getDataSources` → `useDataSources` | `mocks/sources.ts` | `SourcesPage` | `GET /sources` | `GET /sources` → `DataSourceOut`, same fields, `coverage` in % like the mock | `GET /api/v1/sources` | ✅ |
| 11 | **Direct import** `COICOP_CATEGORIES` from `@/mocks/categories` | `mocks/categories.ts` | `PricesPage` (category filter options) | not through the API layer | `GET /reference/coicop` (hierarchy, `snake_case`, all values as text, no `shortName`) | `GET /api/v1/categories` (API-08: hierarchy and metadata), division level | ❌ **stays in the production build** (blocks FE-13) |

Summary: 5 functions are ready or nearly ready (#1, #6, #7, #9, #10), 1 needs pagination (#8), and the 5 that feed the Dashboard and Categories pages (#2 to #5, #11) have no endpoint yet.

## 3. Fields needed for the missing endpoints

Shapes below are the ones the screens use today (`src/types/index.ts`, camelCase, like Egemen's schemas). Values come from the engine (ENG), not from raw prices.

**`GET /overview?start&end`** (replaces #2 and #4)

| Field | Type | From | Used for |
|---|---|---|---|
| `asOf` | `YYYY-MM` | last complete period of the index | "Referans dönem" |
| `lastUpdated` | ISO date-time | date of the last engine run | Topbar |
| `isDemo` | bool | `false` for real data | demo banners (audit P1-3) |
| `metrics[]` | `{id, value, change, trend[]}` for `cumulative`, `monthly`, `annual`, `tracked-products` | headline index; count of products in the index | 4 KPI cards |
| `groups[]` | `{code, name, weight, monthly, annual, annualChange, contribution, trend[]}` for the 13 divisions | division indices; weights from `2026_weights.csv` (level 2); contribution = weight × change / 100 | group cards, contribution panel, bar chart |

The current `KpiMetric` also carries Turkish UI text (`label`, `comparisonLabel`) and display flags (`unit`, `changeUnit`, `higherIsWorse`). **Proposal: keep these in the frontend** and let the API send only numbers. One less thing to keep in sync, and an English version (review point 12) stays a frontend change.

**`GET /inflation?start&end[&category=code]`** (replaces #3 and #5)

| Field | Type | Used for |
|---|---|---|
| `series[]` | `{period: YYYY-MM, monthly, annual, index}` | headline trend chart; category trend vs headline |
| `category` (only with `category`) | `{code, name, weight, monthly, annual, annualChange, contribution}` | category detail header |
| `children[]` (only with `category`) | `{code, name, annual, weight}` for the level below | "Alt gruplar" list |

To decide in PM-03: index reference (February 2026 = 100, task 3.4) and how `annual` is shown before 12 months of data exist (null rather than a number).

**`GET /categories`** (replaces #11)
`{code, name, shortName, level, parentCode, weight}`; at least the 13 divisions (level 2). `weight` as a number, not text. `shortName` ("Gıda", "Konut"…) is needed for compact labels; if the API has no short names, the frontend keeps a small fixed list of 13 labels (UI text, not data).

## 4. Other findings

1. **`PricesPage.tsx` imports `COICOP_CATEGORIES` directly from `@/mocks/categories`** (line 7). Even with `VITE_USE_MOCK_DATA=false`, this mock file (illustrative weights, fake subgroups) is bundled in production. FE-13's acceptance ("no mock import left in the production build") cannot pass until #11 has an endpoint. Added to the audit list as P1 for FE-13.
2. **Every mock call goes through `delay()`** (simulated latency) and the 66 product panels are generated with a fixed random seed: fine for mock mode, nothing to port.
3. **Mock values do not follow the real data** (audit P2-8): COICOP codes in `01.1.1.1` format instead of 7-digit TÜİK codes (`0111121`); division weights differ from `data/weights/2026_weights.csv` (food 24.97 % vs 24.4444 %); series start in 2021 while real data start in 2025–2026; product IDs `P-…`. FE-06 should rebuild the mocks from the contract's example JSON (`src/mocks/contract/*.json`), so mock mode and real mode return the same shapes and realistic codes.
4. **`useCities` is never used**: either add a city filter to the Prices page (FE-10) or drop `/cities` from the frontend's needs.
5. **`/reference/weights` and `/reference/coicop` return every value as text** (`"24.4444"`, `snake_case` names). If the frontend reads them directly, it needs a conversion; serving them through `/categories` with typed numbers avoids it.

## 5. Questions for PM-03 (Alperen)

1. Paths: `/overview` for the dashboard (summary + 13 groups) and `/inflation` for series, as in the plan, instead of the 4 paths the frontend calls today? If yes, I align `httpApi.ts` (FE-04).
2. Response shapes: OK to start from section 3 (frontend types, numbers only, no UI text)?
3. `/prices`: `limit`, `offset` and a total count (header or wrapper object)?
4. `/categories`: hierarchy with numeric weights and short names, or does the frontend read `/reference/coicop` and convert?
5. Stubs (API-05): can the 4 missing endpoints first return fixed example JSON, so I can switch the frontend to the real API before the engine is connected?

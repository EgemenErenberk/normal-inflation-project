# Frontend audit (FE-01)

- **Branch audited:** `backend-development`, commit `56f09d1` (2026-12-01), folder `frontend/`
- **Date:** 2026-12-02 · **Author:** Lucas Fovet (frontend owner)
- **Scope:** build checks, then a page-by-page review in mock mode and in real-API mode, at 1366 px, 1920 px and 390 px (mobile). No code was changed: fixes go to FE-03 (P1) and FE-14 (P2), each as a separate PR.

## Priorities

| Priority | Meaning |
|---|---|
| **P1** | Blocks the build or the run, breaks the dashboard, or shows wrong information once real data is connected. Must be 0 before the week 2 gate (FE-03, FE-13). |
| **P2** | Usability, mobile layout, consistency or code quality. Fixed during FE-14, or earlier if the page is touched anyway. |

## 1. Build checks

| Check | Command | Result |
|---|---|---|
| Install | `npm ci` | OK in 8 s, 0 vulnerabilities (`npm audit`) |
| Production build | `npm run build` (`tsc -b && vite build`) | OK, 0 errors, 0 TypeScript errors |
| Type check | `npx tsc --noEmit -p tsconfig.json` (strict, `noUnusedLocals`, `noUnusedParameters`) | OK, 0 errors |
| Lint | none in the repo (`.oxlintrc.json` was removed, no `lint` script) | Run once outside the repo, see below |
| Console | mock mode, 7 routes × 3 screen sizes | 0 errors, 0 warnings, no horizontal page overflow |

One-off lint runs (no file added to the repo):
- `oxlint` 1.96 (default rules): 0 problems. With the `suspicious` rules: 4 `Array#sort()` warnings, all false positives (each call sorts a copy, e.g. `[...data].sort()`).
- ESLint 9 + `eslint-plugin-react-hooks` (recommended rules): 2 errors, both `set-state-in-effect` in `PricesPage.tsx` (lines 112 and 116), see P2-9.

Build output: one JavaScript file of 810 kB (239 kB gzip); Vite warns that it is above 500 kB (P2-10).

**Result: the build is clean. There is no P1 in mock mode.** All P1 issues below appear when the frontend is switched to the real API (`VITE_USE_MOCK_DATA=false`), which is the goal of week 2.

## 2. P1 issues

| ID | Page / file | Problem | How to check | Proposed fix | Task |
|---|---|---|---|---|---|
| P1-1 | Dashboard, Categories · `services/httpApi.ts` | The frontend calls 4 endpoints that do not exist in the backend: `/inflation/summary`, `/inflation/trend`, `/categories`, `/categories/{code}`. The backend has `/meta`, `/retailers`, `/cities`, `/sources`, `/prices`, `/products/{id}/history`, `/reference/coicop`, `/reference/weights`; the plan names `/overview` and `/inflation`. Dashboard and Categories cannot work with real data. | Compare `httpApi.ts` with `backend/app/api/router.py` | Fix the paths and response shapes in the API contract first (PM-03), then align `httpApi.ts` (FE-04) | PM-03, FE-04, API-08/11/12 |
| P1-2 | All pages · `context/DateRangeContext.tsx` | Every data hook waits for `/meta` to compute the date range. If `/meta` fails (backend down, database error), `metaError` is stored but never shown: all pages stay on loading skeletons forever, with no error message and no retry. Seen with the backend stopped. | `VITE_USE_MOCK_DATA=false`, backend stopped, open `/` | Show `ErrorState` with a retry when `metaError` is set (layout or each page) | FE-03, FE-07 |
| P1-3 | All pages · `layout/PageIntro.tsx` (`DemoNotice`), `ui/Controls.tsx` (`DemoBadge`), `layout/Sidebar.tsx` | The "Gösterim amaçlı demo veri" banner, the "DEMO VERİ" badges and the sidebar label are always displayed, even in real-API mode. `meta.isDemo` and `isUsingMockData` exist but are never used. With real data the site would say its numbers are fake (FE-13 acceptance: no mock data and no demo label in production). | Real-API mode: banners still there | Display them only when `isUsingMockData` or `meta.isDemo` is true | FE-03, FE-13 |
| P1-4 | Sidebar · `layout/Sidebar.tsx` | "Veri akışı aktif" (data flow active) with a green dot is hard-coded. It is also shown while the API is unreachable (seen in real-API mode with the backend stopped). | Real-API mode, backend stopped | Derive the status from `/meta` (and `/sources`): active, delayed, or unavailable | FE-03 (review point 3, 23/11) |

## 3. P2 issues

| ID | Page / file | Problem | Proposed fix |
|---|---|---|---|
| P2-1 | Top bar, mobile · `ui/Controls.tsx`, `layout/Topbar.tsx` | The period selector appears twice below 640 px (top bar and second row), and the page title is cut ("Kategori A…"). Cause: `cn()` is plain `clsx`, so `hidden sm:inline-flex` passed by the top bar does not override the component's own `inline-flex`. (Review point 8.) | Use `max-sm:hidden` on the top-bar instance, or add `tailwind-merge` to `cn()` |
| P2-2 | Charts, mobile · `charts/*Chart.tsx` | Month labels overlap on the x axis at 390 px ("Kas 2025Oca 2026Mar 2026…"): the tick interval depends on the number of points, not on the chart width. (Review point 9.) | Compute the interval from the width, or use `minTickGap` / short labels on small screens |
| P2-3 | Prices, mobile · `pages/PricesPage.tsx` | At 390 px only ID, COICOP and store are visible; price and change are reached only by scrolling the table sideways, with no visual hint. (Review point 7; still to check on a real phone.) | Card layout or fewer columns below 640 px, or a scroll hint |
| P2-4 | Prices · `pages/PricesPage.tsx` | The "Değişim" column does not say what it compares: it is the change since the first observation in the selected range (`change` in `mockApi.ts`). Egemen also asked to define the exact meaning of `change` in the API. (Review point 6.) | Header tooltip or subtitle, e.g. "Seçili dönemin başına göre"; same definition in the API contract |
| P2-5 | Prices · `pages/PricesPage.tsx` + `/prices` | The page paginates on the client, but the backend returns at most 200 rows by default (500 maximum). With real data the list and the count ("66 ürün gözlemi") would be silently cut. | Server-side pagination (`limit`, `offset`, total count) in the contract, or a "first 200 results" message |
| P2-6 | Top bar · `layout/Topbar.tsx`, mocks | "Son güncelleme" shows 03 Kas 2026 while the sources page shows successful runs up to 21 Kas 2026. The meaning of "last update" is not defined. (Review point 2.) | Define it in the contract: date of the last index calculation, plus "data through" |
| P2-7 | Dashboard, Categories | Red has two meanings: a price increase (badges) and "above headline inflation" (category cards and bars). (Review point 11.) | Keep red/green for changes only; another marker for "above headline" |
| P2-8 | Mocks · `mocks/*.ts` | Mock data do not follow the real data: COICOP codes in `01.1.1.1` format while the TÜİK basket uses 7-digit codes (`0111121`); basket weights differ from `data/weights/2026_weights.csv` (e.g. food 24.97 % vs 24.4444 %); "Elektrik" sold by "Eczane Ağı"; product IDs `P-…` unlike the pipeline IDs. | Rebuild the mocks from the API contract shapes and real reference data (FE-05, FE-06) |
| P2-9 | Prices · `pages/PricesPage.tsx` lines 112 and 116 | Two `setState` calls directly inside `useEffect` (React lint `set-state-in-effect`): one extra render on each filter change. Not visible today. | Derive the search value from the URL and reset the page in the filter handlers |
| P2-10 | Build | Single 810 kB JavaScript file (Vite warning). | Lazy-load the pages (`React.lazy`) or split `recharts` into its own chunk |
| P2-11 | Tooling | No lint command and no frontend tests, while FE-01 and QA tasks expect them. | Add a `lint` script (oxlint or ESLint with the React hooks rules) in a small PR |
| P2-12 | Config · `vite.config.ts`, `.env.example` | No dev proxy: with the default `VITE_API_BASE_URL=/api/v1` the dev server cannot reach FastAPI; with `http://localhost:8000/api/v1` it relies on CORS (API-16). The backend allows `http://localhost:3000` (our dev port), while API-16 in the plan says `http://localhost:5173`: keep 3000 or change both. `allowedHosts: true` accepts any host name (fine for development only). The plan calls the switch `VITE_USE_MOCK`, the code `VITE_USE_MOCK_DATA`. | Add `server.proxy['/api']` for development; keep one variable name and document it |
| P2-13 | Period selector · `context/DateRangeContext.tsx` | Presets 2Y and 3Y exist, but real collection starts in 2025–2026 (index reference: February 2026 = 100). They would show the same range as "Tümü". | Hide presets longer than the available data, based on `meta.firstPeriod` |

## 4. Points of the 23/11 review

| Point | Status on `backend-development` |
|---|---|
| 1, 4, 5 | Closed (24/11) |
| 2 Last update date | Open → P2-6 |
| 3 "Veri akışı aktif" hard-coded | Open → P1-4 |
| 6 What "Değişim" compares | Open → P2-4 |
| 7 Mobile table columns | Open → P2-3 (real phone check still needed) |
| 8 Period selector twice on mobile | Open → P2-1 (cause found) |
| 9 Month labels on mobile | Open → P2-2 |
| 10 | Later (unchanged) |
| 11 One meaning per colour | Open → P2-7 |
| 12 English version | To ask the professor (unchanged) |

## 5. Already in place (no change needed)

- Service layer with a mock / real switch (`services/index.ts`, `apiClient.ts`, `httpApi.ts`, `mockApi.ts`): most of FE-04 exists; still missing: request timeout, and the final paths from PM-03.
- Backend response schemas (`backend/app/schemas/inflation.py`) use the same camelCase field names as `src/types/index.ts` for meta, retailers, sources, prices and product history.
- Loading, error and empty states (`ui/States.tsx`) are used on every data block (base for FE-07).
- Accessibility basics: skip link, labelled navigation, `aria-label` on icon buttons, `role="alert"` on errors, Escape closes the mobile menu.
- Strict TypeScript settings, 0 vulnerabilities, no console errors in mock mode.

## 6. Next steps

1. PM-03 (today): fix the endpoint list and response shapes with Alperen, including `/overview`, `/inflation`, categories, pagination of `/prices` and the meaning of `change` and `lastUpdated` (P1-1, P2-4, P2-5, P2-6).
2. FE-03: P1-2, P1-3, P1-4 in one PR on `backend-development` (no change to the backend).
3. FE-04 to FE-06: align `httpApi.ts`, types and mocks with the contract (P1-1, P2-8).
4. FE-14: P2 issues, starting with the mobile ones (P2-1 to P2-3).

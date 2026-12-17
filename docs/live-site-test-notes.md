# Live site test notes (FE-17, first pass)

- **Site:** http://87.248.157.119:8080 (production build served by FastAPI)
- **Date:** 2026-12-13, 22:00 (Istanbul) · **Tester:** Lucas Fovet (frontend owner)
- **Data shown:** last ingestion 13 Dec 2026 09:34, last successful calculation 13 Dec 2026 05:53, data cut-off 11 Dec 2026
- **How:** built-in browser of the Claude desktop app (Chromium), desktop width and mobile emulation (375 × 812). Only normal use of the site: pages, filters, and the API responses the site itself requests. Nothing was changed on the server; the period filter used during the test was set back to "3 Ay".
- **Re-test:** 2026-12-15 after the dual-method deployment (section 4).
- **Scope:** first pass of FE-17. The full browser matrix (Chrome, Firefox, Edge at 1366 and 1920 px) is FE-16.

## 1. Summary

| Area | Result |
|---|---|
| Pages load (Overview, Categories, Prices, Sources, About) | ✅ all load, all API calls return 200 |
| Console errors | ✅ none on any page, desktop and mobile |
| Figures match Egemen's 11 Dec report | ✅ +1.08 % (Dec, provisional), +0.59 % (Nov), 92.58 % coverage, 411 / 17 items, 569,246 series, index 100.00 / 100.59 / 101.67 |
| Headline consistent with the 13 groups | ❌ **No** (L-1) |
| Mock data removed from the production build (FE-13) | ❌ No (L-4) |
| Mobile layout | ✅ readable; one cut axis label (L-8) |

## 2. Findings

| ID | Priority | Page | Finding | Evidence | Suggested action |
|---|---|---|---|---|---|
| **L-1** | **P1** | Overview, Categories | **The headline monthly change does not match its own groups.** The headline shows **+1.08 %** for Nov→Dec. Weighting the 13 group changes shown on the same page by their TÜİK weight × common coverage gives **+0.61 %**, on the same basket (the weights add up to 92.57 %, the page shows 92.58 % coverage). | `/api/v1/preview/comparisons`: `"method": "root_mean_square"`. The About page says the headline averages the **squared** price relatives per item and takes the root, while the full-basket index uses Jevons. A root-mean-square is always ≥ the geometric mean, and the gap grows with the spread of price changes. | Use the same item link (Jevons, as validated in spec v0.5 and D-01) for the headline, the groups and the research index, or explain clearly why they differ. The research index (101.67) is chained from the headline, so it carries the same gap. |
| L-2 | P2 | Overview | **November has two statuses.** The index history marks Nov 2026 `accepted_closed`, while the Oct→Nov comparison reports `status: "provisional"`. | `/preview/history/headline-series` vs `/preview/comparisons` | One status per month, everywhere |
| L-3 | P2 | About | **The method text is out of date.** It does not mention the research index (October 2026 = 100) or its chaining, and says the general index is only shown for the full basket, while the site shows it at 92.58 % coverage. | About page, "Hesaplama" | Update the text together with the methodology document |
| L-4 | P1 (FE-13) | All | **The production build still contains all mock data.** A real-API build (`VITE_USE_MOCK_DATA=false`) of `feature/headline-index-chart` includes the demo data (e.g. the mock source "Eczane Ağı"). Two causes: `services/index.ts` imports `mockApi` statically, and `PricesPage.tsx` imports `COICOP_CATEGORIES` from `@/mocks/categories`. | `npm run build`, then search `dist/assets/*.js` | FE-13 (separate PR) |
| L-5 | P2 | About | Developer text shown to visitors: "Gerçek verilere geçmek için VITE_USE_MOCK_DATA=false ve VITE_API_BASE_URL değişkenlerini tanımlayın." | About page, "Teknik Durum" | Remove it (FE-13 PR) |
| L-6 | P2 | Overview, all pages | **"2 Yıl" and "3 Yıl" are meaningless for the index.** "3 Yıl" sets Jan 2024 – Dec 2026, while the index exists only from Oct 2026: the chart is squeezed into the right edge, and the "36 aylık birikimli değişim" card shows "—" with the reason "period not complete", which is not the real reason. | Overview, period buttons | Hide presets longer than the available index history, or show "not enough history" |
| L-7 | P2 | Prices | **Period presets differ between pages.** Prices opens on "1 Yıl" and offers "Tümü"; Overview and Categories open on "3 Ay" without "Tümü". | Top bar on each page | Same presets and default everywhere (FE-12: "the selected period applies to all pages") |
| L-8 | P2 | Overview, mobile | The last x-axis label of the research index chart ("Ara 2026") is cut at the right edge at 375 px. | Mobile emulation | Add right padding to the chart |
| L-9 | P2 | Prices | The "Mağaza" filter (355 options) mixes retailers and city names (Adana, Adıyaman…). | Store drop-down | Separate stores and cities, or group the city-level sources |
| L-10 | Info | Overview | Category 12 (insurance and financial services): 7 items, 100 % common coverage in December, +0.49 %. In October–November it was missing 0.91 points of basket weight. | Overview cards, `/preview/comparisons` | — |

## 3. Next steps

1. L-1 and L-2: decision on the item link before the 20 Dec delivery (Egemen, team).
2. L-4 and L-5: FE-13 PR.
3. L-3: method text, with the methodology document update.
4. L-6 to L-9: FE-14 (P2) and FE-12.
5. FE-16: full browser matrix, then a second FE-17 pass on the final build.

## 4. Re-test after Egemen's update (2026-12-15, 00:50)

Egemen deployed the dual-method version (`feature/dual-method-inflation`, new frontend bundle `index-BrqL9qNm.js`). Same method as the first pass; no console errors, all API calls 200.

| ID | Status | Detail |
|---|---|---|
| L-1 | ✅ **Fixed** | The headline is now Jevons: **+0.61 %** for Nov→Dec and **+0.04 %** for Oct→Nov. Both reconcile with the 13 groups (weighted by TÜİK weight × common coverage: 0.613 % on 92.58 %, 0.044 % on 77.49 %). RMS is shown separately as "Alternatif tahmin · RMS · Deneysel gösterge" (+1.08 % / +0.59 %). The research index is now Jevons: Nov 100.04, Dec 100.66 (provisional); the RMS index (101.67) is shown only as the experimental series. |
| L-2 | ⚠️ Explained, still visible in the API | `/preview/history/research-series` marks Nov `accepted_closed` (observation status `closed`), while `/preview/comparisons` still returns `status: "provisional"` for Nov. Egemen's `docs/dual-method-inflation.md` explains that `status` and `observation_status` describe different things (the estimate vs. the index link). The site itself no longer shows the contradiction; worth one sentence in the API documentation. |
| L-3 | ✅ Fixed | The About page now describes Jevons as the primary method, RMS as experimental (and says closeness to TÜİK alone does not prove method quality), and the October 2026 = 100 research indices. The "Tam sepet endeksi" paragraph still says the general index is shown only for the full basket: to align with the research index text. |
| L-4, L-5 | ⏳ Fix in PR #5 (FE-13) | Developer note still visible on the About page; mock data still in the build. Fixed by PR #5 (`feature/fe13-remove-mocks` → `feature/headline-index-chart`), to be re-checked on the live site after it is merged and deployed. |
| L-6 to L-9 | ⏳ Not re-tested in depth | Unchanged by this deployment (frontend changes concern the dashboard and About page only). |
| New | Info | `/preview/comparisons` keeps `method: "root_mean_square"` and `monthly_pct` (RMS) for backward compatibility, with the Jevons value in a new `jevons` object. Clients that read only `monthly_pct` still get RMS: worth keeping in mind for any future consumer of the API. |
| New | P2 (pre-existing, found during FE-13) | In mock mode, the Sources page still calls the real API (`/sources`, `/category-reference`), so mock mode is not fully offline. |

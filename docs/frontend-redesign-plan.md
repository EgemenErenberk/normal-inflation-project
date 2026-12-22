# Frontend redesign plan

Phase 1 establishes the shared visual system and application shell on top of the reviewed COICOP Explorer backend at `04cc5d8`. The homepage, analysis pages and data contracts keep their existing behavior while the subsequent phases redesign their content.

## Current frontend audit

| Area | Current implementation | Decision |
| --- | --- | --- |
| Framework and build | React 19, React Router 7, TypeScript 5.7.3, Vite 8, Tailwind 4 with CSS tokens. Node builds static files into `dist`. The Vite development proxy points to local FastAPI. | Retain the stack and static artifact. Add route splitting at the page boundary. |
| Shell | Fixed sidebar on desktop and a modal-like mobile drawer with Escape handling but no focus trap. Search, date presets and freshness were in a second navigation bar. | Replace with one public header, mobile disclosure, shared page toolbar, skip link, main landmark and footer. Preserve the date context, price lookup and freshness. |
| UI components | Tailwind controls, cards, tables, state components, Lucide icons and chart-specific tooltips. Several pages have their own styling and table density. | Retain useful components. Consolidate visual primitives before reorganizing individual pages. |
| Charts | Recharts 3 provides responsive containers and hover tooltips. Shared chart colors were hardcoded and a global CSS rule suppressed chart focus. Category charts also have local palettes. | Use semantic chart tokens for shared charts. Preserve existing tooltips and gap semantics. Review each chart's keyboard access and provide textual access to values in later phases. |
| Data | SWR 2 deduplicates requests for 60 seconds and disables focus revalidation. Shared date context stores separate preview and market presets. HTTP services present errors and use a 45-second timeout. Existing history flows expose stale status. | Retain request and cache behavior. Add typed Explorer calls using period-scoped keys in Phase 3. Keep page loading and last-good status visible. |
| Localization | Turkish UI, `lang="tr"`, and `tr-TR` number and date formatting. English COICOP names are secondary reference content. There is no locale switcher. | Continue Turkish-first presentation and let search match both languages. Use system fonts without a font-service request. |
| Fixtures | Explicit demo mode imports generated data. The price page directly referenced demo category data for that mode. | Preserve the demo switch. Compile the demo branches away when building with `VITE_USE_MOCK_DATA=false` and inspect the real-mode bundle. |
| Tests and accessibility | Node tests cover periods, headline charts, category presentation and source monitoring. TypeScript and Vite are configured. The frontend package has no lint script or lint configuration. Browser accessibility coverage is limited. | Retain those tests, verify the shell with a browser, and add route- and chart-level coverage in later phases. |
| Responsiveness | Content uses responsive grids, chart containers and horizontally scrolling data tables. The sidebar costs desktop width. | Give pages a shared wide container. Keep horizontal scroll local to wide tables and check each redesigned page at 390, 768 and 1440 px. |

## Information architecture and route migration

| Current | Target | Phase |
| --- | --- | --- |
| `/` | Ana Sayfa, keeping the existing URL and using Jevons as the single public headline | 2 |
| `/kategoriler`, `/kategoriler/:code` | Published division comparison and details, with deeper links into the Explorer | 4 |
| `/kesfet`, `/kesfet/:code` | Enflasyonu Keşfet, with publication month and search in the URL | 3 |
| `/arastirma` | Jevons research workspace with publication metadata, contribution rankings and experimental RMS under disclosure | 4 |
| `/hakkinda` | Metodoloji ve Hakkımızda on the same URL | 4 |
| `/fiyatlar`, `/kaynaklar` | Existing product lookup and source monitor with the same URLs and query parameters | Preserved |

The header exposes implemented routes only. In research mode the legacy category page sends subgroup links to the Explorer with the selected month, while the division-only category API keeps its existing contract.

## Phase 2 homepage

The research-mode homepage shows the latest published Jevons rate, the comparison period and observation cutoff, the primary index chart, six divisions and positive and negative headline contributors. The period control changes the chart range. The selected headline remains the latest available Jevons publication. The chart also offers a table of monthly levels with explicit unavailable periods.

The headline and chart use `/preview/history/research-series`, with the date context reading `/preview/history/meta` and `/preview/meta`. The six featured divisions come from a single `/preview/coicop` request for the headline month. Movers use the same month's `/preview/coicop/contributions?level=7&limit=3`. The homepage matches both period and revision digest before showing corresponding COICOP rows. The service ranks contributions in percentage points. A global ranking by rate still requires an API contract or a separately scoped export.

`/arastirma` retains the detailed coverage, experimental RMS comparison, period changes, calculation and ingestion timestamps, and comparison-month selector. The homepage discovery link now opens `/kesfet`; individual price observations remain available at `/fiyatlar`. The earlier dashboard remains available for non-research configurations.

## Phase 3 Explorer

`/kesfet?ay=YYYY-MM&q=...` opens divisions or a debounced search and `/kesfet/:code?ay=YYYY-MM` opens a shareable node. The root response, immediate children and search results use the same scoped sorting and CSV controls. History requests load on the detail route with 6, 12, 24 or 36 months. The history chart preserves missing rates and the accessible history list also shows contribution in percentage points.

SWR keys include publication month, observed revision digest and the relevant query, code, level or history bounds. Explorer reads the existing history revisions endpoint to identify the selected digest and verifies that the displayed node, child, search and ranking rows match. History arrives as one response and must match the selected month digest. Last-good reads carry a stale notice. Rankings are fetched at one chosen level, five results per direction. Search requests 30 results within the API cap of 100. CSV exports include only the visible rows, mark their scope, keep numeric precision, escape formula-like text, and use UTF-8 BOM, semicolon delimiters and decimal commas. Import the COICOP code column as text in Excel to retain leading zeros.

## Phase 4 public pages

- Categories use the same COICOP publication rows as the Explorer. The overview sorts the 13 divisions by the selected rate, contribution or coverage measure, with a shared zero baseline and written row values. Division details use one node response and one history response. Links to children preserve `?ay=` and use Explorer routes.
- Research keeps the Jevons headline, monthly history and index ahead of the experimental RMS comparison. It checks the selected revision in the research series and rankings, exposes the stored observation cutoff and calculation time, and takes the ingestion timestamp separately from market metadata. Publication evidence and prior revisions are disclosed on demand.
- The separate `?gorunum=teknik` views preserve legacy category diagnostics, longer windows and previously available research controls. The primary category and research pages keep Jevons contributions distinct from legacy RMS results.
- Prices retain the search, retailer and category filters, date presets, recorded units and history chart. The existing price API exposes no independent ingestion-source filter. Sources retain the source and status filters, expandable groups and sortable tables. The source records expose successful transfer metadata and lack per-source first and last observation dates.
- Methodology presents the measurement, weights, coverage, contribution and index in plain language. The recorded policy describes internal review. The page makes no claim of independently verified approval or institutional endorsement.

Release-readiness checks should cover price and source success states with captured responses from the real API, keyboard traversal and chart alternatives, narrow and zoomed layouts, revision changes and last-good states, and real-mode asset and API compatibility. The localhost snapshots validate the published inflation pages separately from market-data success flows.

## Design and reuse

- Shared surfaces use `#FFFFFF`, `#F5F7F7` and `#EEF3F2`. Ink is `#172B29`, accent and decreases use `#087367`, increases use `#9A460F`. Signs, status words and line style carry meaning alongside color. Existing token names remain valid for legacy pages.
- The shell uses a system sans stack, tabular numerals, an 82rem maximum content width, 1rem to 2rem responsive gutters, and a 0.5rem control radius. Tailwind utilities and shared CSS classes define spacing, borders, buttons, fields and status treatments.
- Reuse `AppLayout`, `SiteNavigation`, `Controls`, `States`, `Card`, `Table`, `ChartTooltip` and existing number/date helpers. Prefer real labels, native controls and links. Use the shared loading, empty and retry states.
- Use solid closed lines and dashed provisional lines, clear legends, disabled chart animation where useful, and gaps for missing months. Avoid deriving data from visual formatting. Keep row values available outside the tooltip.
- Retain one visible page-level heading and logical section heading levels. Verify keyboard navigation, focus visibility, native radio arrow keys, mobile disclosure Escape and focus return, and status announcements. Restore focus appropriately when future route interactions change content. Check AA contrast and zoom, and respect reduced motion.

## API integration and statistical presentation

Use the existing preview history metadata and research series for publication status and the index. Keep the existing accepted month and base policy, and use the latest applicable stored Jevons publication and coverage. Keep last ingestion, calculation time and observation cutoff separate. Show partial windows, prior-year weight previews, stale history and unverified recovery as appropriate. RMS belongs on research pages as an experimental method.

For the Explorer, use `/preview/coicop`, its node detail, `search`, `contributions`, and node `history` resources through the existing client and SWR. Request the roots first and immediate children only on demand. Key requests by period and the applicable code, query, level or date range. Read the history-status response header when wiring Explorer results. Rankings are level-specific and capped at 50, search is capped at 100, and node history is capped at 36 months. Label search as a bounded result set, sort and export only the visibly scoped rows, and make the scope explicit in the UI and CSV. Global sorting and complete exports require a separate contract.

Keep rates and percentage-point contributions separate. Show `rate_basis` when a node uses published category items and show the contribution availability reason when applicable. Label official reference weights, allocated basket weights, covered weights and normalized contribution weights separately. Seven-digit allocated weights are allocated shares. Use `null` for unavailable values and show measured zero. Display-level rounding leaves source values and CSV precision intact. Preserve chart gaps and keep provisional recovery status visible.

## Performance, migration and rollback

Keep builds local, split by route, reuse Recharts and SWR, avoid new runtime font requests and keep dashboard assets compact. Measure both initial-home and total bundle payloads. Route splits still share the primary chart library on the current homepage, so measure shared chart payload again during Phase 2. Use period-aware cache keys and bounded requests. Existing backend/API build flags continue to select the release mode.

Keep old URLs usable with the SPA fallback and deploy a complete frontend artifact as a reviewed unit. Retain the preceding complete `dist` artifact, including matching hashed chunks, for rollback. Restore that artifact if navigation, date filtering or preview data fails. API, history and publication artifacts remain independent of the frontend rollback.

## Acceptance criteria for remaining phases

| Phase | Acceptance criteria |
| --- | --- |
| 2 · Homepage | At 390, 768 and 1440 px, show the latest Jevons monthly result with comparison period, cutoff and publication status from the API. Show the research chart, selected categories, positive and negative movers, concise coverage and methodology, and working links to available analysis. Verify empty, stale, partial, recovery, zero and error states. Keep advanced comparison and heavy tables out of the homepage. |
| 3 · Explorer | Verify all hierarchy levels and deep links, breadcrumbs, bilingual search, filters, scoped sorting and CSV, history gaps, truthful weight labels, period/cache invalidation, and null versus zero. Verify request counts during navigation and label result caps. |
| 4 · Categories, research, methodology | Keep all 13 divisions and working legacy URLs. Provide category comparison, contributions and trends, route to deeper levels, label RMS experimental, preserve published history and statuses, and keep source monitoring and product lookup accessible. Describe methodology, the team, weights, limitations and independence. |
| 5 · Accessibility and performance | Verify responsive layouts and keyboard flows, AA contrast, chart alternatives, localization and reduced motion. Test missing, stale, provisional and failed requests. Run type checks, tests and production build and record initial and total bundles. |
| 6 · Reviewed release | Verify locally built real-mode static assets, deep links, cache behavior, same-origin APIs and data parity. Review release notes and rehearse complete frontend artifact rollback. Obtain approval before any production operation. |

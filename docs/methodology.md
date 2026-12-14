# Inflation engine methodology · Week 1

| Decision | Week 1 implementation and approval status |
|---|---|
| D-01 Elementary index | **Pending team approval.** The Week 1 research note proposes Jevons: 100 × geometric mean of matched product price relatives. The arithmetic primitive is covered by the existing validation suite. |
| D-02 Monthly observation price | **Pending team approval.** The sprint prototype uses the arithmetic mean of valid observations for each product series, as specified in ENG-10. The research note describes geometric aggregation for TÜİK scanner and online prices. Confirm the project rule against actual collection frequencies before deployment. |
| D-03 Missing and invalid prices | **Confirmed for prototype.** Use matched samples only. Report missing, invalid and nonpositive prices and one-sided series. **Pending:** any imputation policy. |
| D-04 Hierarchical weights | **Pending team approval.** Set C demonstrates bottom-up aggregation with conditional shares applied once at each level. The supplied workbook's Category Summary covers the 2026 basket's 13 main groups. Product mapping, lower-level shares and production weight loading require separate validation. |
| D-05 Base and chain linking | **Pending team approval.** The research note records the official 2025 = 100 reference and illustrates linking through December. The prototype tests the linking formula. Confirm project base, link periods and available history before generating a series. |
| D-06 Missing categories | **Pending Egemen's coverage decision.** The prototype does not publish a headline index from an incomplete basket. |

## Price record contract

The CSV uses ISO dates and text COICOP codes with leading zeros. Each price must already be quoted per declared unit. For example, 25 TRY per 500 g package becomes 25 TRY per package in the raw source and must be converted upstream to 50 TRY/kg before submitting a record with unit kg. The existing normalization script remains available for raw listings. Canonical records support g, mg, gr, kg, mL, cL, L, lt, litre and adet and assume TRY if the currency column is absent. Confirm production tariff units and source identity with the data dictionary.

Exact normalized duplicates are collapsed. When observations with the same product, date and source disagree on price, unit or COICOP code, all conflicting rows are reported and excluded pending a source precedence rule. Monthly matches require the same product key, source, normalized unit and COICOP code. A product name change does not split an otherwise stable series. A source change appears as separate unmatched series. Date ranges use an inclusive start and exclusive end.

## Project inputs

- The 21-day execution plan, ENG-01–10 and decisions D-01–06.
- TÜİK CPI Methodology and Its Application to the Inflation Project, the supplied Week 1 research note.
- Week 03 Category Weights workbook, Basket and Category Summary tabs.
- Week 04 Calculation Engine Validation and its test file.

## Backend adapter

The PostgreSQL adapter uses daily observations from the same raw tables used by the product history service. It requires one supported two-digit category and uses a bounded period. Product keys are qualified with their PostgreSQL schema. The adapter preserves an existing product COICOP code and falls back to the requested main group when the source has no code. It assumes listing prices are TRY per pack and divides by the declared quantity before physical unit conversion. Rows with missing pack metadata are excluded and reported. Confirm the price basis, currency assumption and pack coverage against the live extract before using results.

The earlier D-06 note describes the full-basket prototype. The separate [research indicators and deployment guide](dual-method-inflation.md) documents policy-gated common-basket research levels and the independent Jevons and experimental RMS series.

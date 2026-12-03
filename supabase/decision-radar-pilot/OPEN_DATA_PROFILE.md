# DR02/DR03 open-data profile proposal (not activated)

User authorization to collect and use data is recorded for the private TEST project, subject to supplier rights. It is not a third-party license or authorization to activate a changed production model. Canonical DR-0.1 weights and components are unchanged.

| Original | Open candidate | Formula / interpretation | Status |
|---|---|---|---|
| Sahm | BLS national CPS current vintage | Current three-month unemployment average minus minimum previous 12 three-month averages. For the documented October 2025 gap, require rounded equality of complete-window and available-two-month minima, otherwise DATA_GAP. | Implemented TEST; current October 2026 result 0.00 pp. Not historical PIT. |
| Claims 4-week MA vs 52-week minimum | DOL published SA four-week MA year-over-year | 100*(MA4/current release comparable prior-year MA4 - 1). A year-over-year labor stress comparator, not distance from annual trough. | Candidate only; dated Nov25 release Table regular state programs identifies both same-vintage numbers. Historical canonical 55-week series still required. |
| ISM PMI | Census M3 shipments | 100*(mean latest 3 seasonally adjusted monthly shipment levels / mean preceding 3 - 1). Nominal realized manufacturing demand/output, not purchasing managers diffusion or real output. | Candidate; official XLSX files published, API now requests free key. Adapter and calibration pending. |
| ISM New Orders | Census M3 new orders | Difference in consecutive non-overlapping 3-month growth rates, percentage points, using seasonally adjusted total manufacturing levels and full 9-month window. Nominal booked demand, not survey diffusion. | Candidate; same source. |
| NFCI | OFR published global FSI | 100 minus empirical midrank percentile against previous five years of daily levels (at least 1000). Higher = lower observed relative global market stress. | Implemented TEST as separate L1; 1300 rows, no canonical leakage. Not US-specific NFCI. |
| Fund flows | SEC N-PORT fund net flows / net assets | 100*(monthly sales + reinvestment, if compatible with definition, minus redemptions)/prior month net assets, aggregate using matched fund universe and consistent treatment of ETF share creation. Exact line mapping and ETF treatment must be verified before implementation. | Candidate only; no weekly equivalence, publication lag, fund universe and historical comparability must be assessed. |
| Fund flows alternative | Fed H.8 commercial bank loan growth | 13-week change in consistent SA weekly balances, separately named credit channel. Does not measure equity flows. | Candidate only; use only if explicitly approved as change to economic construct. |

## Sources and gates

- BLS https://www.bls.gov/regions/mid-atlantic/data/xg-tables/ro3fx9584.htm, https://www.bls.gov/opub/copyright-information.htm.
- DOL official historical form https://oui.doleta.gov/unemploy/claims.asp and dated release https://oui.doleta.gov/press/2026/112526.pdf. Source-native official 55 consecutive SA weeks in one consistent revised vintage preferred. ETA 539 state file reconstruction did not reproduce the official series; do not activate approximation. 
- Census official https://www.census.gov/manufacturing/m3/historical/timeseries.html; https://api.census.gov/data/timeseries/eits/m3.html; seasonally adjusted M3 historical XLSX, verify data units and version.
- OFR https://www.financialresearch.gov/financial-stress-index/; https://www.financialresearch.gov/financial-stress-index/data/fsi.csv. Store only government-published aggregate FSI; no proprietary underlying component series. OFR notes informational use only; no decision should depend solely on it. Observed availability, no inferred past publication time.
- SEC N-PORT open datasets: verify disclosure lag, exact fields, net asset denominator, fund classification and amendments before any score.
- Fed H.8 https://www.federalreserve.gov/releases/h8/; candidate only.
- Restricted source contracts remain blocked pending documented permission for intended storage/processing: ISM (time series/derived works), Chicago Fed NFCI (rights for intended investment use), ICI (permission and AUM). FRED access terms do not authorize bypass.

## Activation gate

No proxy may populate a canonical field with a different measurement. New model version DR-0.2-OPEN-PILOT only after review: source rights, exact adapters, observed-vintage vs historical-PIT separation, weights/anchors calibrated on prior observations, comparison with DR-0.1 and benchmark, full regression, explicit owner approval of methodology, production migration and scheduler verification. Candidate indicators do not yield a combined score until complete. No trades, no paid data or production change.

# Controlled source substitution — DR-0.2-OPEN-PILOT

Status: FULL_PILOT in isolated TEST, 2026-12-03; predictive validity unvalidated; NOT production activated.

## Standing policy

1. Preserve the economic question, directional interpretation, independent domain coverage and original domain weights where possible. Prefer an equivalent original series, then a different primary-source measure of the same construct, then an explicitly named proxy. Never impute a missing observation to fabricate coverage. If no defensible measurement exists, report DATA_GAP.
2. Require lawful source rights, exact source/series identity, documented universe, units, adjustment, cadence, release/availability, revision handling, and raw-to-technical-to-business lineage. Owner consent does not replace third-party licensing.
3. Document what changes economically (including lag, breadth, price effects, geographic scope, and omitted participants). Use a distinct metric and model version for material substitutions. No silent canonical overwrite or trend comparison across versions.
4. Normalize with a transparent directional or empirical rule specific to the substitute; retain sign and distinguish level from acceleration. A normalization reference distribution is not an out-of-sample predictive validation.
5. Calculate data coverage and substitute weight separately. Full coverage means all required inputs are available; it does not certify decision or forecast quality. Require full regression, source refresh/cadence checks, historical-vintage and out-of-sample testing before decision-use production activation. No automatic trades.
6. Revert to DATA_GAP if a source becomes unavailable, rights expire, periods are inconsistent, or inputs are stale. A complete pilot is not authorization to automate future releases using a pinned snapshot.

## Active TEST profile

| Original measurement | Open measurement | Formula / economic trade-off |
|---|---|---|
| Sahm | BLS national CPS current vintage | Current three-month unemployment average minus minimum previous 12 three-month averages. For documented October 2025 gap, require rounded equality of complete-window and available-two-month minima, otherwise DATA_GAP. Live-observed, not historical PIT. |
| Claims 4-week MA vs 52-week minimum | DOL published SA four-week MA year-over-year | 100*(MA4/current release comparable prior-year MA4 - 1). Inverse piecewise score with anchors -20,-10,0,10,20% -> 100,75,50,25,0. A year-over-year labor stress comparator, not distance from annual trough. Same-release values; possible base effects. |
| ISM PMI | Census M3 durable shipment breadth | 100*(number of growing groups + 0.5*unchanged)/10. Compare sum of latest three months to preceding three months for ten disjoint durable industry groups (A21SVS,A27SVS,A31SVS,A32SVS,A33SVS,A34SVS,A35SVS,A36SVS,A37SVS,A39SVS), seasonally adjusted nominal USD. Direct breadth score. Not survey expectations, nondurable or services activity, or real volume. |
| ISM New Orders | Census M3 total orders growth | g=100*(sum latest 3 months/sum preceding 3 months-1). Score=50+sign(g)*midrank_percentile(abs(g), prior absolute 3m growth)/2; 63 prior comparisons in this vintage, min 60. Zero is neutral; not PMI diffusion or acceleration. Nominal; large orders and price changes can influence result. |
| NFCI | OFR published global FSI | 100 minus empirical midrank percentile against previous five years of daily levels (at least 1000). Higher = lower observed relative global market stress. Not US-specific NFCI, not direct funding-cost measure. |
| Fund flows | Treasury TIC SLT table 1 foreign net purchases of US corporate equities / matching holdings | 100*sum last three monthly net US sales to foreign residents / foreign holdings at beginning of that three-month period. Score is empirical midrank percentile versus 40 prior three-month ratios, min 36, same consistent SLT series since Feb 2023. Positive is net foreign buying; not US domestic fund/ETF creations or all equity flows. Monthly, publication lag, shorter reference regime. |

## Weighting

DR02: labor 30% (Sahm, payroll, claims: 10% each); demand 30% (breadth/orders: 15% each); inflation 20%; output 20% (IP/GDP: 10% each). Substitutes 40% of weights; all eight input values present.
DR03: real yield 30%; reserves 25%; global stress 25%; foreign equity flows 20%. Substitutes 45% of weights; all four inputs present.
Unchanged metrics keep DR-0.1 normalization. Higher = more supportive. Results sum score * weight; no renormalization for missing data.

## Sources, timing, and validation

- BLS https://www.bls.gov/regions/mid-atlantic/data/xg-tables/ro3fx9584.htm and https://www.bls.gov/opub/copyright-information.htm.
- DOL official historical form https://oui.doleta.gov/unemploy/claims.asp and dated release https://oui.doleta.gov/press/2026/112526.pdf. Source-native official 55 consecutive SA weeks in one consistent revised vintage preferred. ETA 539 state file reconstruction did not reproduce the official series. Pilot manually extracted two same-release MA4 values (current 196000, year-earlier 224000).
- Census https://www.census.gov/manufacturing/m3/historical/timeseries.html; seasonally adjusted historical XLSX naicsvsp.xlsx and naicsnop.xlsx. Jan 2021–Sep 2026, 12 series x 69 months, including aggregate shipments as diagnostic. Confirmed workbook ZIP integrity and September totals against full report (Nov 3). Latest full October release was scheduled Dec 3 at 10 ET; pilot uses September full vintage before that release, not October advance. Dynamic report PDF text and screenshot returned different vintages; not mixed. All values from verified original workbooks.
- OFR https://www.financialresearch.gov/financial-stress-index/; aggregate CSV only. 1300 daily observations through Nov 30. Observed availability, no inferred past release time.
- Treasury https://home.treasury.gov/data/treasury-international-capital-tic-system-home-page/tic-forms-instructions/securities-b-portfolio-holdings-of-us-and-foreign-securities and https://ticdata.treasury.gov/resource-center/data-chart-center/tic/Documents/slt_table1.txt. Grand Total 99996, exact equity position and net-sales columns, 44 months each Feb 2023–Sep 2026. Hash of normalized source TSV text; no fabricated pre-break history.
- ISM/NFCI/ICI external terms not overridden by owner's permission. No FRED bypass; no paid data.
- Supabase TEST run DR-TEST-OPEN-FULL-20261203-01, as_of 2026-12-03T01:51:14.293325Z. DR02 69.595115633, DR03 41.085615163. Both FULL_PILOT, coverage 1; old DR-0.1 remains DATA_GAP. Model and five open L1 results saved with raw lineage; 918 new raw observations, 2422 total. Regression: independent weighted recomputation, component coverage, lineage, baseline isolation, idempotency, missing source fail-closed, cleanup PASS.
- Current code is deliberately pinned to this pre-release reviewed vintage; generalized future source ingestion, release-calendar integration, persistent production deployment and historical/PIT predictive validation remain pending. DOL manual extraction not yet automated. Python parser source added; live XLSX decoding executed using CRC-checked JS; standalone Python tests not executed. No automatic trade or scheduler change.

## Additional candidates

SEC N-PORT domestic fund flows may complement TIC after verified exact monthly fields, AUM universe and disclosure lag. Fed H.8 credit growth is a separate credit-channel diagnostic, not equity flows. Neither is silently blended into this pilot.

# Copart (CPRT) — teammate audit review

- **Reviewer:** Ansh Doshi
- **Team:** Three Musketeers — FIN 67110, Fall 2026
- **Review preparation date:** December 11, 2026
- **Reviewed commit:** `346275b81ed01c15c9101b32c83b617916203972`
- **Status:** Personal source checks and marks confirmed on December 12, 2026. Ansh disclosed AI assistance for cross-verification. A separate AI-free pass remains unconfirmed.

## 1. Scope and conclusion

This review addresses the existing 11-row Copart section of `AUDITS.md`, the original worksheet, saved closing price, annual valuation inputs and three supplemental valuation scenarios. It does not replace a full audit of every claim in the original analyst report.

The AI-assisted source review supports all ten existing numerical marks. The original worksheet's missing valuation is correctly disclosed. On December 12, Ansh agreed with all 11 existing marks and reported no corrections.

| Scoped count | Result |
|---|---:|
| Supported rows | 10 |
| Errors | 0 |
| Missing | 1 |
| Total rows | 11 |

## 2. Earnings release and worksheet audit

Amounts are USD millions unless stated otherwise. Line numbers follow the saved source numbering used in the team audit, not the SEC HTML display numbering.

| Row | Claim | Current / comparative figure | Source | Proposed mark |
|---:|---|---|---|---|
| 1 | Total revenue | 1,210.944 / 1,155.030 | Exhibit 99.1, line 34 | Correct |
| 2 | Gross profit | 501.966 / 536.998 | Exhibit 99.1, line 40 | Correct |
| 3 | Operating income | 364.424 / 430.694 | Exhibit 99.1, line 45 | Correct |
| 4 | Net income attributable to Copart | 326.992 / 403.714 | Exhibit 99.1, line 54 | Correct |
| 5 | GAAP diluted EPS | $0.35 / $0.41 | Exhibit 99.1, lines 57 and 178 | Correct |
| 6 | Non-GAAP diluted EPS | $0.37 / $0.41 | Exhibit 99.1, line 179 | Correct |
| 7 | Revenue growth | +4.8% | Exhibit 99.1, line 34; calculation below | Correct |
| 8 | Operating income decline | 15.4% | Exhibit 99.1, line 45; calculation below | Correct |
| 9 | ACV partial-period revenue | $32 million | Exhibit 99.1, line 11 | Correct |
| 10 | November 30, 2026 closing price | $31.95 | Saved `price_observation.json` | Correct against saved observation |
| 11 | Original worksheet valuation | Not computed | Original `worksheet.md` | Missing |

Revenue growth = (1,210.944 / 1,155.030 - 1) × 100 = 4.8409%, rounding to 4.8%.

Operating income growth = (364.424 / 430.694 - 1) × 100 = -15.3868%, rounding to -15.4%.

The supplemental scenario model does not retroactively fill the missing original worksheet result.

## 3. Annual filing inputs and cash-flow basis

| FY2026 input | USD millions (shares in millions) | Saved annual filing line |
|---|---:|---:|
| Net income attributable to Copart | 1,484.270 | 2114 |
| Depreciation and amortization | 238.466 | 2178 |
| Capital expenditures | 337.363 | 2197 |
| Diluted weighted-average shares | 956.860 | 2118 |
| Service revenue | 3,969.520 | 2097 |

Model-defined owner cash flow = 1,484.270 + 238.466 - 337.363 = **1,385.373 million**. This is not conventional cash-flow-statement free cash flow.

## 4. Reproducible scenario results

Inputs: 5,000 draws; Python random seed 313; triangular distributions (minimum, mode, maximum): cash-flow multiplier (0.80, 1.00, 1.20), growth (0%, 2%, 3%), required return (8%, 10%, 12%). Saved market price: $31.95.

For each draw the model uses `(base_cash_flow + scenario_delta) * multiplier * (1 + growth) / (required_return + rate_shift - growth) / shares`. The reported statistic is the median. The same random draws are reused across scenarios.

| Case | Cash-flow impact ($M) | Rate shift | Saved median | Reproduced median | Result |
|---|---:|---:|---:|---:|---|
| Base | 0.00 | 0 | $17.59 | $17.59 | PASS |
| Fed raises rates | -69.27 | +1 percentage point | $14.93 | $14.93 | PASS |
| More salvage vehicles, weaker bids | -25.40 | 0 | $17.27 | $17.27 | PASS |
| ACV growth | +24.00 | 0 | $17.90 | $17.90 | PASS |

Scenario calculations:

- Fed: -5% × 1,385.373 = -69.26865 million.
- Salvage: (1.10 × 0.88 - 1) × 3,969.520 × 20% = -25.404928 million.
- ACV: 160 × 25% - 16 = +24.00 million.

Run the companion script from its directory:

```bash
python reproduce_copart_scenarios.py
```

Verified output from the AI-assisted execution:

```text
Owner cash flow: 1,385.373 million; shares: 956.860 million; close: $31.95
Base: cash flow change +0.00 million; median $17.59 [PASS]
Fed raises rates: cash flow change -69.27 million; median $14.93 [PASS]
More salvage vehicles, weaker bids: cash flow change -25.40 million; median $17.27 [PASS]
ACV growth: cash flow change +24.00 million; median $17.90 [PASS]
All four medians reproduced.
```

**Local-run evidence:** Ansh executed `py reproduce_copart_scenarios.py` in Windows PowerShell. The [local execution screenshot](copart_scenario_local_run.png) shows all four expected medians, four PASS results, and the final message “All four medians reproduced.” A local script reproduction is not an unassisted fresh-clone test of the entire desk.

## 5. Separate findings outside the existing 11-row audit

The scoped counts above must not be presented as a full audit of `verified_report.md` or the professor's fixed-claim checklist. The following concerns from the AI-assisted review should be considered by the team, separately from the existing marks:

| Original report concern | Correct figure or source | Evidence |
|---|---|---|
| Operating margin of 32.36% references older data | FY2026: 1,652.590 / 4,666.209 = 35.4161% (35.42%) | FY2026 Form 10-K, consolidated income statement |
| Historical EPS growth of 4.2% uses FY2017–2018 data | Latest annual GAAP diluted EPS: $1.55 versus $1.59, approximately -2.52% using rounded EPS | FY2026 Form 10-K, consolidated income statement |
| ACV contribution attributed to annual filing | $32 million partial-period revenue; cite quarterly release | Exhibit 99.1, saved line 11 |

These are potential stale-data/citation issues in the original report, not new errors in the existing 11-row table. Verify the original wording and exact saved annual source line numbers before changing any audit counts. Retain the original report and automated Verifier marks. Expand the full audit in accordance with the professor's checklist if needed; report revised counts separately.

## 6. Source links

- [Course project requirements](https://cinderzhang.github.io/FIN67110-Fall2026/project.html)
- [Course audit checklist](https://cinderzhang.github.io/FIN67110-Fall2026/reference/audit-checklist.html)
- [Pinned team repository](https://github.com/zainnn12/FIN67110-Fall2026/tree/346275b81ed01c15c9101b32c83b617916203972)
- [AUDITS.md](https://github.com/zainnn12/FIN67110-Fall2026/blob/346275b81ed01c15c9101b32c83b617916203972/AUDITS.md)
- [SEC quarterly release — Exhibit 99.1](https://www.sec.gov/Archives/edgar/data/900075/000119312526482831/cprt-ex99_1.htm)
- [SEC FY2026 Form 10-K](https://www.sec.gov/Archives/edgar/data/900075/000119312526405731/cprt-20260731.htm)
- [Saved price observation](https://github.com/zainnn12/FIN67110-Fall2026/blob/346275b81ed01c15c9101b32c83b617916203972/runs/live/CPRT_2026-12-01/price_observation.json)
- [Original worksheet](https://github.com/zainnn12/FIN67110-Fall2026/blob/346275b81ed01c15c9101b32c83b617916203972/runs/live/CPRT_2026-12-01/worksheet.md)
- [Scenario demo](https://github.com/zainnn12/FIN67110-Fall2026/blob/346275b81ed01c15c9101b32c83b617916203972/runs/live/CPRT_2026-12-01/scenario_demo.json)

## 7. Reviewer confirmation and AI disclosure

ChatGPT assisted with the source comparisons, arithmetic, standalone Python reproduction and preparation of this document.

**Personal confirmation:** Ansh reported personally reviewing the 11 source rows with AI cross-verification. On December 12, 2026, he confirmed agreement with all existing marks and reported no corrections. A separate AI-free pass remains unconfirmed.

**Confirmed scoped counts:** 0 errors and 1 missing valuation in the 11-row table.

# Three Musketeers decision log

| Decision or issue | How we caught it | Change and remaining work |
|---|---|---|
| Accept the earnings release exhibit actually named in the 8-K | Target's Item 2.02 named Exhibit 99. The desk originally looked only for Exhibit 99.1. | Accept the cited Exhibit 99 when the filing supports it. Keep the true exhibit label in the manifest and report. |
| Keep one copy of the relevant quarterly filing section in the analyst request | The Target request sent the same 10-Q twice. The model rejected 70,930 input tokens against a 65,536-token limit. | Extract quarterly MD&A with the original line numbers. Reuse the saved filing to validate quotes. |
| Keep worksheet facts in the source's units and period | A Target worksheet response attached operating income to the wrong reporting period. The worksheet hook also refused a converted cash-flow figure. | Let the model select an eligible release line. Render the actual line in code and keep arithmetic in the worksheet. |
| Require a comparable annual basis for MSGR | Krishmi found matching annual Form 10 inputs that the original worksheet selector missed. The 10-Q covered a single pre-spin quarter. | Use the matched Form 10 and keep its accessions, periods, units and line citations. [Manual recomputation](runs/lab07/KRISHMI_MANUAL_REVIEW.md) |
| Read the consolidated total for Copart | The December 1 desk attempt stopped at the release table. Copart labels total revenue as total service revenues and vehicle sales. | Recognize the consolidated label and check current and prior quarter values against the saved income statement. |
| Save the worksheet's displayed liquidity values | Copart's exact median dollar volume ended in half a cent. The report rounded it to cents, and the hook refused the rounded value because the worksheet JSON saved only the unrounded figure. | Store the unrounded and rounded values from the Python calculation. Regenerate the worksheet from the saved live output and keep the report hook in force. |
| Test the README on a teammate's computer | Ansh produced an Apple report from a fresh Windows clone with setup and UTF-8 help. His Walmart and Microsoft runs needed retries and completed on a local liquidity-fix branch. | Record the assistance and versions. A repeat run from the published branch will show whether the current setup works from the README alone. [Ready-check record](AUDITS.md) |
| Treat verification marks as claim-level evidence | MATW's Verifier reported 4 wrong and 37 unsupported claim instances. Ansh found date tokens among the wrong marks. | Preserve the original marks and verify core claims from the filings. Clarify dates, periods and evidence in analyst output before relying on a view. [MATW audit](MATW_REVIEW_ANSH_COMPLETED.md) |
| Keep Financial Datasets as the current close and volume source | The working runs pull pricing at runtime, and the screen has gaps for some tickers. | Record the source and date of each close. Review LSEG coverage and access if the instructor requests it. |

We keep filing selection, period matching, arithmetic, and post-run evidence checks in code or direct review. The model drafts the narrative and selects an insight from available evidence.

## What the join changed

The saved NVIDIA exercise reached partial joined outputs before the prior provider stopped. Its fallback files support individual filing facts. They cannot establish a difference between an independent run of the parts and a completed joined desk. See the [full eleven-claim comparison](LAB09_NVDA_COMPARISON.md).

| Parts alone | Joined desk | Filing check |
|---|---|---|
| NVDA core claims have no saved standalone report | No completed joined NVDA report in this comparison | The saved 8-K exhibit supports the cited earnings figures in the fallback. Join effect unavailable. |
| NVDA valuation view and deciding number unavailable | Joined worksheet and view unavailable for that run | The fallback explains the missing annual or TTM basis. Join effect unavailable. |
| Seeded worksheet checked separately | The same numerical check guards the final report path | The seeded proof records refusal of the arithmetic error. [Hook evidence](runs/lab07/hook_proofs/seeded_result.txt) |

The joined workflow is now demonstrable on AAPL, WMT, and MSGR using Purdue GenAI. A matched, independent parts-alone comparison is still open.

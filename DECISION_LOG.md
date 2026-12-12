# Three Musketeers decision log

| Decision or issue | How we caught it | Change and remaining work |
|---|---|---|
| Accept the earnings release exhibit actually named in the 8-K | Target's Item 2.02 named Exhibit 99. The desk originally looked only for Exhibit 99.1. | Accept the cited Exhibit 99 when the filing supports it. Keep the true exhibit label in the manifest and report. |
| Keep one copy of the relevant quarterly filing section in the analyst request | The Target request sent the same 10-Q twice. The model rejected 70,930 input tokens against a 65,536-token limit. | Extract quarterly MD&A with the original line numbers. Reuse the saved filing to validate quotes. |
| Keep worksheet facts in the source's units and period | A Target worksheet response attached operating income to the wrong reporting period. The worksheet hook also refused a converted cash-flow figure. | Let the model select an eligible release line. Render the actual line in code and keep arithmetic in the worksheet. |
| Require a comparable annual basis for MSGR | Krishmi found matching annual Form 10 inputs that the original worksheet selector missed. The 10-Q covered a single pre-spin quarter. | Use the matched Form 10 and keep its accessions, periods, units and line citations. [Manual recomputation](runs/lab07/KRISHMI_MANUAL_REVIEW.md) |
| Read the consolidated total for Copart | The December 1 desk attempt stopped at the release table. Copart labels total revenue as total service revenues and vehicle sales. | Recognize the consolidated label and check current and prior quarter values against the saved income statement. |
| Save the worksheet's displayed liquidity values | Copart's exact median dollar volume ended in half a cent. The report rounded it to cents, and the hook refused the rounded value because the worksheet JSON saved only the unrounded figure. | Store the unrounded and rounded values from the Python calculation. Regenerate the worksheet from the saved live output and keep the report hook in force. |
| Test the README on a teammate's computer | Ansh produced an Apple report from a fresh Windows clone with setup and UTF-8 help. His Walmart and Microsoft runs needed retries and completed on a local liquidity-fix branch. Krishmi produced KO and PEP reports from a later fresh clone with setup help and a UTF-8 workaround. | The desk now uses explicit UTF-8 for the worksheet and report files. The README-only result remains unverified. [Fresh-clone record](AUDITS.md) |
| Treat verification marks as claim-level evidence | MATW's Verifier reported 4 wrong and 37 unsupported claim instances. Ansh found date tokens among the wrong marks. | Preserve the original marks and verify core claims from the filings. Clarify dates, periods and evidence in analyst output before relying on a view. [MATW audit](MATW_REVIEW_ANSH_COMPLETED.md) |
| Keep Financial Datasets as the current close and volume source | The working runs pull pricing at runtime, and the screen has gaps for some tickers. | Record the source and date of each close. Review LSEG coverage and access if the instructor requests it. |

We keep filing selection, period matching, arithmetic, and post-run evidence checks in code or direct review. The model drafts the narrative and selects an insight from available evidence.

## What the join changed

**Matched offline comparison completed for MSGR.** The worksheet ran separately from the joined desk. Both runs used the same saved analyst output, closing prices, and [Form 10 information statement](runs/lab07/MSGR_evidence/Form10_0001193125-26-409182_information.txt). The joined run reused the saved Verifier output. No fresh model calls were made.

| Parts alone | Joined desk | Filing check |
|---|---|---|
| The standalone worksheet computed −$25.087 million in annual owner cash flow, 12.077 million diluted shares, and a $0.00 low case per share. The saved November 20 close was $254.55. | The joined desk produced a byte-identical worksheet and included it in the final report. Offline replay matched the saved final report. | Form 10 accession `0001193125-26-409182` supports the annual inputs. The [manual recomputation](runs/lab07/KRISHMI_MANUAL_REVIEW.md) shows the arithmetic. The [saved prices](runs/desk/DESK_2026-11-22_13-31-53-865623/agent/MSG_Rangers_Corp_2026-11-22_13-31-54-793145/worksheet_closes.json) supply the close. |
| Running the numeric hook separately passed the clean worksheet and refused an added unsupported value of `987654321` at line 1. | The joined workflow ran the hook automatically. Its finalizer refused the same altered worksheet before writing a final report. | Both paths used the same source evidence. The deliberately added value has no source in that evidence. |

The joined desk preserves the standalone calculation and runs the source check before releasing the report. The worksheet's SHA-256 was `7090404d23ff2ae17798f216e5de525ed673abeba235169e9b2b35a5c85113f3` in both runs. The earlier [NVIDIA exercise](LAB09_NVDA_COMPARISON.md) has partial analyst outputs and a fallback filing comparison.

To reproduce the clean comparison, use the saved MSGR agent folder linked above. Copy it to a temporary folder for the standalone worksheet, and leave the original folder in place for the joined run.

```bash
uv run --project equity_research_team --locked python skills/spinoff-worksheet/worksheet.py "$STANDALONE_COPY" MSGR --offline --distribution-date 2026-10-26 --form10-evidence runs/lab07/MSGR_evidence/Form10_0001193125-26-409182_information.txt --form10-accession 0001193125-26-409182
uv run --project equity_research_team --locked python one_desk.py run MSGR --saved-team "$SAVED_MSGR_AGENT_FOLDER"
```

# Three Musketeers equity desk — Product manual

## The client and question

The client is a long-term individual investor seeking capital appreciation with moderate risk tolerance. The desk asks whether the filings support a value range and whether the current price leaves a margin of safety. The same desk can research a public company directly or screen for new spinoffs. For companies outside the spinoff workflow, the report supplies company analysis and identifies the spinoff screen as not applicable.

## Run the desk

Clone the team repository and follow the [README setup](README.md#run-the-desk). The desk uses SEC EDGAR for filings and reported facts, Financial Datasets for close and volume observations, and Purdue GenAI Studio for the analyst and Verifier model calls. Set the credentials in the repository-root `.env`.

```bash
uv sync --project equity_research_team --locked
uv run --project equity_research_team --locked page
```

Keep the terminal open and visit the local address it prints. If port 8000 is in use, follow the [README port instructions](README.md#run-the-desk). Enter a ticker and select **Run joined desk**. Enter `SCREEN` to search the registry for an eligible spinoff. A successful run saves the joined report, the analyst report with Verifier marks, a worksheet, and the source manifest in a timestamped run folder. Use `AAPL` to see a company report or `MSGR` to see a spinoff with a matched Form 10 valuation.

## Saved evidence demo

Start the desk from the repository root. A fresh clone can run **SCREEN** from
the included saved registry. To run **MSGR** or **AAPL** offline, first
complete a live run for that ticker or obtain its saved team folder from a
teammate. Use the folder inside the run's `agent/` directory. It must contain
the verified report, worksheet Markdown and JSON, saved closes, and manifest.
Set the paths before starting the page. In PowerShell, use
`$env:EQUITY_DESK_SAVED_MSGR = "path/to/the/MSGR/agent/folder"` and the
corresponding AAPL variable.

```bash
export EQUITY_DESK_SAVED_MSGR="path/to/the/MSGR/agent/folder"
export EQUITY_DESK_SAVED_AAPL="path/to/the/AAPL/agent/folder"
uv run --project equity_research_team --locked page
```

1. Open the local address printed in the terminal. Enter `SCREEN` and select
   **Run from saved evidence**. Find MSGR and its saved next checks for the
   comparable parent asset figure and the 20-trading-day close.
   **Research MSGR** starts live research with this registry record.
2. Enter `MSGR` and select **Run from saved evidence**. The joined report uses
   the saved Verifier output and checks the worksheet and final report with the
   numeric hook. The November 30 demo used a November 27, 2026 close of **$270.93**,
   **12.077 million** diluted shares, a **$490.8 million** annual cash-flow
   hurdle, and a fiscal 2026 filed basis of **−$25.087 million**. See the
   separation audit for the exact Form 10 and exhibit lines.
3. In the hypothetical scenario, enter **3** and select **Calculate and save
   scenario**. If the annual after-tax cost already included is **$2 million**
   and the replacement costs **$5 million**, the increment is **$3 million**.
   The scenario shows **−$28.087 million** and a low-case value of **$0.00**
   per share. This example uses assumed costs. The filed transition-service
   amounts and the reported cash-flow basis remain visible in the report.
4. Select **Verify offline replay**. The page reloads the saved display and the
   hypothetical scenario. The run folder contains the byte comparison and
   saved tracker and scenario files in `replay/`.
5. Enter `AAPL` and select **Run from saved evidence**. The page saves the
   ordinary joined report with the worksheet and hook results.

For the same saved demo at the terminal:

```bash
uv run --project equity_research_team --locked python one_desk.py run SCREEN --saved-screen
uv run --project equity_research_team --locked python one_desk.py run MSGR --saved-team "$EQUITY_DESK_SAVED_MSGR"
uv run --project equity_research_team --locked python one_desk.py run AAPL --saved-team "$EQUITY_DESK_SAVED_AAPL"
uv run --project equity_research_team --locked python one_desk.py replay runs/desk/DESK_<timestamp>
```

### Tracker evidence limits

- The MSGR audit has accession-specific readings of the Form 10 information
  statement and filed agreements. It also uses two saved parent Forms 8-K
  for the transition-services terms, employee plan allocation, distribution
  completion, and NHL consent. Later runs use saved sources first and fetch
  confirmed links with the SEC client. For other accessions the desk
  surfaces cited contract mentions for review and leaves unsupported fields
  unknown.
- The MSGR pro forma includes **$28.939 million** in contractual TSA payments
  before tax. The comparable annual after-tax baseline and the cost of replacing
  those services are unknown. The tracker shows standalone cash flow as unknown.
  Verified increments require a reviewed filing-backed pair of annual after-tax
  amounts. The tracker subtracts only replacement less included cost, and shows
  partially adjusted cash flow until standalone evidence is complete.
- To supply reviewed terms, use `--cost-review PATH`. The JSON file contains a
  list with one entry per arrangement. Use `arrangement`, `status`,
  `description`, `timing`, and `citations`. Copy the full citation objects from
  `decision_tracker.json` and check the saved lines. For a supported adjustment,
  also supply `basis_accession`, `basis_period`, `units` equal to
  `annual after-tax USD millions`, and the reviewed `included` and
  `replacement` values. Conflicting disclosures and unavailable or undisclosed
  terms stay out of arithmetic. A source quote identifies evidence for review.
  The desk does not infer a tax adjustment. To record a complete review, wrap
  the list in an object under `arrangements`. Add `coverage` with
  `all_material_recurring_costs_reviewed: true` and the exact saved
  `citations` that support that coverage. Every reviewed arrangement must have
  a supported, comparable cost pair for the desk to show standalone cash flow.
- A later run in the same run root compares its filing accessions with the
  previous successful snapshot. A newer, comparable post-spin full-year
  disclosure can meet the prior price hurdle or fall short of it. If the desk
  cannot establish a comparable new annual basis, the trigger stays unresolved.
  A dated regular close and a cited diluted share count can support the price
  hurdle before the cash-flow evidence is complete.

## How the desk works

```mermaid
flowchart TD
  UI[Browser] -->|subprocess command| Desk[One-desk run]
  CLI[Terminal] -->|same command| Desk
  Desk -->|SCREEN| Seeker[Seeker and saved registry]
  Seeker -->|registry file| Picker[Fixed-rule picker]
  Picker -->|selected ticker| Tools[SEC and market-data tools]
  Desk -->|direct ticker| Tools
  Tools --> Research[Research Analyst]
  Research --> Financial[Financial Analyst]
  Financial --> Advisor[Investment Advisor]
  Advisor --> Manager[Strategy Manager]
  Manager --> Verifier[Verifier checks claims against saved evidence]
  Verifier -->|saved report and marks| Worksheet[Investor persona and Python valuation]
  Worksheet -->|saved worksheet| Hook[Numeric evidence hook]
  Hook --> Report[Joined report]
  Report -->|saved files| Replay[Offline replay]
```

- **Command join.** The browser starts the same run command as the terminal.
- **Code join.** Code controls the run order, selection rules, and calculations. Manager corrections have a fixed order and a limit.
- **File joins.** The picker, Verifier, worksheet, and final assembler read saved artifacts from the previous step. The hook refuses unsupported numbers in the worksheet and final output. The Verifier separately records claims as correct, wrong, or unsupported. Those marks can remain in a saved team report even when its worksheet passes the hook.
- **Replay.** A saved report can be reassembled from the run files without network or model calls. The replay checks whether its output matches the original.

## Live record

| Week | Company and release | EDGAR Accepted time | First report commit time | 24-hour result |
|---|---|---|---|---|
| Nov. 9–15 | No weekly report found in the repository | — | — | No evidence on file |
| Nov. 16–22 | MATW fiscal 2026 results for the period ended Sep. 30 | Nov. 20, 8:22:14 a.m. EST | Nov. 20, 10:52:13 p.m. EST | Inside the window. [Report](https://github.com/zainnn12/FIN67110-Fall2026/blob/bda922d626e4c59cd0ba1129063360731b01e421/runs/live/MATW_TEAM_WORKSHEET_FINAL/MATW_LIVE_REPORT.md) |
| Nov. 23–29 | No weekly report found in the repository | — | — | No evidence on file |
| Nov. 30–Dec. 6 | CPRT fiscal first-quarter results for the period ended Oct. 31 | Dec. 1, 6:30:40 a.m. EST | Dec. 1, 11:12:14 a.m. EST | Inside the window. GitHub verified by 11:12:50 a.m. EST. [Report](https://github.com/zainnn12/FIN67110-Fall2026/blob/ea8c6ddf645b590347d0623ffcb502574a55b303/runs/live/CPRT_2026-12-01/CPRT_LIVE_REPORT.md) |

## Audit results

| Report | Automatic Verifier marks | Evidence review and scope |
|---|---|---|
| MATW, November 20 live report | 16 correct, 4 wrong, 37 unsupported | Ansh checked the timing, operating cash flow, prior close, and recorded Verifier totals. The prior close comes from market data. The worksheet left the valuation uncomputed. |
| CPRT, December 1 live report | 4 correct, 8 wrong, 75 unsupported | Ansh confirmed completing the final source review without AI on December 12. He found 10 supported rows, 0 errors, and 1 missing original worksheet valuation. His initial review used AI cross-verification and reproduced the scenario results locally. [Contribution](runs/live/CPRT_2026-12-01/COPART_AUDIT_ANSH.md) |

See [audits and ready-check record](AUDITS.md). We chose MATW because it has a timed report and a teammate's source review. We chose CPRT because its release presents a combined revenue label and reports both GAAP and adjusted EPS, which exercise the desk's source selection.

Ansh's December 1 Windows fresh-clone test produced an Apple report from published commit `a1d0091` with setup and UTF-8 help. Walmart and Microsoft also produced reports after retries on his local liquidity-fix branch. On December 12, Krishmi reported that JPM completed with the hook passing on `346275b` after she restored the saved line endings and changed the port. She then tested `2453590` on Windows in a new clone. The factor preregistration check passed, and KO and PEP produced final reports with the hook passing after AI setup help and a UTF-8 workaround. Both recommendations remained **Under review**. The desk now uses explicit UTF-8 for the worksheet and report files. The README-only result remains unverified. [Fresh-clone record](AUDITS.md#windows-fresh-clone-run--krishmi-appuhamilage)

## Client recommendation

**Pass on initiating an MSGR position under our current worksheet assumptions.** The matching annual Form 10 basis gives owner cash flow of **−$25.087 million**. The worksheet floors the capitalized value at zero when owner cash flow is negative. The local November 30 demo compared that low case with a saved November 27 close of **$270.93 per share** and returned **Low** conviction. The result applies to the worksheet's assumptions and available periods.

The team would revisit this view when a filing supplies comparable post-spin earnings, depreciation and amortization, capital expenditures, and diluted shares. Positive owner cash flow and a supported low-case value above the price would warrant another review. Inherited obligations and insider purchase evidence also affect conviction. [Krishmi's recomputation](runs/lab07/KRISHMI_MANUAL_REVIEW.md) · [Worksheet rules](skills/spinoff-worksheet/worksheet_config.json)

## Hit rate and base rate

| Evidence | Recorded view at entry | Subsequent price result | Scored? |
|---|---|---|---|
| MATW weekly live report | Valuation not computed. Pre-reaction view time uncaptured. | No eligible view-to-price comparison in the saved record | No |
| MSGR local valuation demo | Price above low-case value. Low conviction. | $278.66 on December 4, 2026, up 2.85% from the $270.93 reference close used in the demo. [Saved price follow-up](runs/lab07/MSGR_PRICE_FOLLOWUP.md) | No. Descriptive price follow-up. |
| CPRT weekly live report | Valuation not computed | No eligible view-to-price comparison in the saved record | No |
| **Totals** | **0 eligible comparisons** | **Hit rate and same-sample base rate uncomputed** | — |

The separate Costco [CRSP analysis](runs/wrds/crsp_reaction_methodology.md) has
eight historical event reactions through December 2025, including two positive
reactions.

### Prospective factor check

The [v2 registration](runs/factor_check/factor_preregistration_v2.json) preserves
the [original registration](runs/factor_check/factor_preregistration.json) and
the 35%, 40%, and 25% weights. Use the first eligible regular close strictly
after the latest scoring input became available. The score must be frozen before
that close. Compare the issuer with SPY over the same dates, ending 20 trading
sessions later. A score of at least 50 predicts positive excess return. The hit
rate uses completed positive predictions as its denominator. The base rate uses
all completed eligible observations. With zero completed observations, both
rates are uncomputed.

The joined run reads `runs/factor_check/observations_v2.json` and
`runs/factor_check/spy_regular_closes_v2.json` when they are supplied. Use a JSON
list of observations with `ticker`, `distribution_date`, `factor_inputs`,
`available_at` timestamps keyed by the three factor inputs, `day20_closed_at`,
`frozen_at`, and `regular_closes` keyed by date. The SPY file is a JSON list
with `date`, `closed_at`, and `close` per regular session. Record time-zone
offsets and use the actual exchange close time, including early closes. Supply
the complete benchmark session sequence. The desk reports missing inputs or
forward closes as pending. Score capture and benchmark collection still require
a saved evidence feed. The supplied v2 prospective sample is empty.

## Decision log

See the [decision log](DECISION_LOG.md) for the filing and worksheet errors we found, the checks we used, and the matched offline MSGR comparison.

## Roles and contributions

**Zainab Fashola — Desk integration and live runs.** I connected the analyst workflow, Verifier, and worksheet to the browser interface. I helped set up Purdue GenAI and tested the desk on Apple and MSG Rangers to check both the regular company analysis and the spinoff valuation. I also organized the live filing evidence so our team could trace each report to the filing and its acceptance time.

**Ansh Doshi — Verification and reproducibility.** I checked report claims against SEC filings. For the Matthews International live report, I reviewed the earnings release and filing and commit timestamps, checked the operating cash-flow figures, and reconciled the Verifier totals. For Checkpoint 4, I'm leading the fresh-clone test and will document the result of following the README on my own computer.

**Krishmi Appuhamilage — Spinoff screening and valuation.** I helped shape our screening rules and reviewed the spinoff valuation side of the desk. When the MSG Rangers worksheet marked owner cash flow as not computable, I checked the saved filings and found matching annual figures in the Form 10 for fiscal 2026. Recomputing by hand gave owner cash flow of −$25.087 million and a low-case value of $0.00 per share, which led us to correct the worksheet so it uses the Form 10 basis. I also reviewed Midera Food Processing and First Tracks Biotherapeutics as replacement candidates. On December 1, I set up and ran the desk from published commit `a1d0091` on my own Windows computer using Purdue GenAI.

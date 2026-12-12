# FIN 67110 — Mastering AI for Finance

Coursework and an AI-assisted equity-research desk for Purdue University's FIN 67110, Fall 2026.

The desk uses a file-based pipeline from the seeker to the deterministic pick, from the agent team’s saved run to the worksheet, and from the worksheet to the final report; the hook guards every worksheet and report output, and no model chooses the execution order or recomputes a skill’s numbers.

The Three Musketeers own a factor-check feature that fixes each factor’s definition, direction, weight, point rule, and evaluation window before any return is observed, records every comparison it runs, and reports the resulting hit rate without changing the rules after seeing the outcomes.

## Run the desk

Use Python 3.10 through 3.13. Install the locked environment:

```bash
uv sync --project equity_research_team --locked
```

Copy `.env.example` to a local `.env` in the repository root. Set `FINANCIAL_DATASETS_API_KEY` for prices and volumes and `SEC_USER_AGENT` to your name and contact email for EDGAR.

The team runs the desk with Purdue GenAI Studio. Copy your own Purdue API key from **Settings → Account → API Keys**, then set these two values in `.env`. [Purdue GenAI API documentation](https://docs.rcac.purdue.edu/services/genai/api/)

```dotenv
AI_PROVIDER=purdue
GENAI_API_KEY=your_purdue_genai_api_key
```

Purdue defaults to `gpt-oss:120b`. Set `GENAI_MODEL` to select another vLLM model available to your account. [Purdue hosted models](https://docs.rcac.purdue.edu/services/genai/models/)

The desk also supports OpenAI with `AI_PROVIDER=openai` and `API_KEY`, or Google's Gemini API with `AI_PROVIDER=gemini` and `GEMINI_API_KEY`. Gemini defaults to `gemini-3.1-flash-lite` and supports a `GEMINI_MODEL` override. OpenAI is the default when `AI_PROVIDER` is absent.

The selected provider runs the analyst roles, Verifier, and investor persona. The live-run log shows the provider and model.

Start the web desk from the repository root:

```bash
uv run --project equity_research_team --locked page
```

Keep that terminal open and use the local address printed by the desk. The [default address](http://127.0.0.1:8000/) uses port 8000. If that port is in use, start the desk on another available port, such as 8002.

Windows PowerShell:

```powershell
$env:EQUITY_RESEARCH_PAGE_PORT = "8002"
uv run --project equity_research_team --locked page
```

macOS or Linux:

```bash
EQUITY_RESEARCH_PAGE_PORT=8002 uv run --project equity_research_team --locked page
```

Enter a ticker such as `AAPL` and click **Run joined desk**. Enter `SCREEN` to run the spinoff screen. For saved NVDA or WMT fallback evidence, **Open saved fallback** loads the saved files offline and displays a fallback notice.

Run tests without credentials or network access:

```bash
UV_CACHE_DIR=/tmp/checkpoint3-uv-cache uv run --project equity_research_team --locked pytest -q equity_research_team/tests tests
```

Run the deterministic joined desk from the repository root:

```bash
uv run --project equity_research_team --locked python one_desk.py run TICKER --run-root runs/desk
uv run --project equity_research_team --locked python one_desk.py run SCREEN --run-root runs/desk
```

Each command creates one `runs/desk/DESK_<timestamp>` folder. It contains each part’s output, elapsed-time records, saved filings, the worksheet, hook results, the final report, and a manifest. A screen with no ranked name says “not applicable” and does not pick a company. A ticker outside the seeker registry has “not applicable” spinoff sections. The desk keeps failed-stage logs in `failure.json`. If the SEC evidence is already saved when the agent team fails, the desk assembles a labeled filing-only report and continues the worksheet.

The quarterly extraction reads the release’s period headers and compares revenue and GAAP diluted EPS with tagged SEC facts when it can match both quarter ends and one periodic filing. The desk records missing or conflicting figures and continues with the other evidence. The team run saves the source comparison in `quarterly_release_evidence.json` and any matched SEC facts in `facts_quarterly.json`.

The browser shows a report brief after each completed run. The narrative uses period-labeled filing evidence. The saved analyst draft and Verifier flags remain available in the run folder for review. Use **Download PDF** for the report and its available supporting analysis. Open a local report without rerunning it by adding `?report=DESK_<timestamp>` to the desk URL, using the folder name under `runs/desk`.

To see the client view without running a model, select **Open saved Copart report**. The December 1 report opens with the Hold and the main reasons, including the increase in revenue and the decline in operating profit. The AI scenario cards immediately below it use hypothetical assumptions saved with the demo. The desk reads the cited fiscal 2026 Form 10-K rows, calculates each cash-flow change and compares each scenario with the base Monte Carlo valuation using the same 5,000 draws and saved close. The recommendation and scenarios also appear in the PDF. [Copart report](runs/live/CPRT_2026-12-01/CPRT_LIVE_REPORT.md) · [Scenario inputs](runs/live/CPRT_2026-12-01/scenario_demo.json)

### Decision evidence and valuation

The recommendation panel checks whether the advisor's deciding number can be recomputed from a cited GAAP operating-income or net-income row for the matching current and prior-year quarters. The earnings-release checker prefers consolidated operating income and falls back to reported net income when that row is unavailable. If the citation, measure, or periods cannot be checked, the desk withholds the recommendation and explains the gap. The original research output stays in the run folder for review.

The probabilistic valuation uses 5,000 draws from analyst-defined triangular ranges in `skills/spinoff-worksheet/probabilistic_assumptions.json`. The inputs are owner cash flow, growth, the required equity return, and diluted shares. The current model requires positive comparable annual cash flow and a positive dated close. For ordinary companies it uses matched facts from the latest saved SEC Form 10-K, even when the research report uses a newer 10-Q. The chart shows the annual accession and period separately. The spinoff path uses the comparable basis from the existing worksheet. The percentage is the share of scenarios above the selected price under the displayed assumptions.

Open the chart to test another price. The saved report and PDF use the recorded close. If a prior completed run for the same ticker contains a comparable basis from a different filing, select **Compare prior filing at the same price**. Both sets of assumptions and draws are held constant so the comparison isolates the change in the filing-derived basis. New runs save their results in `decision_analysis.json`, which is included with offline replay.

### Historical CRSP spinoff comparison

Create a reviewed cohort of completed U.S. spinoffs before looking at returns. The cohort JSON has `through_date` (the data cutoff), `benchmark` set to `VWRETD`, and an `events` array. Each event requires `ticker`, `permno`, `accession` (the SEC distribution evidence), `distribution_date`, and `first_regular_close` (the first regular close after distribution). For a security that delists before the end of the window, include `delisted_on` and set `delisting_return_included` only after confirming the export accounts for it. Returns after delisting are treated as cash with no additional return.

Use a WRDS CRSP daily export with `permno,date,total_return` columns and a CRSP VWRETD benchmark export with `date,total_return`. Returns are decimal fractions. Each eligible window uses matched benchmark trading dates from just after the entry close through the last trading day on or before its first anniversary. Missing series and incomplete windows are reported separately.

```bash
python crsp_spinoff_base_rate.py --cohort path/to/reviewed_cohort.json \
  --stocks path/to/crsp_security_returns.csv --benchmark path/to/crsp_vwretd.csv
```

This refreshes `runs/wrds/spinoff_base_rate.json`. The desk includes the reviewed summary in newly completed spinoff reports. A company filing refreshes its valuation, while the cohort summary changes as additional return windows become available.

### Offline replay

Replay a saved run without network access:

```bash
uv run --project equity_research_team --locked python one_desk.py replay runs/desk/DESK_<timestamp>
```

Replay writes `replay/final_report.md` and `replay/replay_proof.json`, including the content comparison and network-call count. The webpage and terminal both start the same joined desk command.

### Spinoff Decision Tracker

Use `SCREEN` to see a reason and a next check for each candidate. Select
**Research** beside a ticker to use that screen's registry record, including
for unranked candidates. A spinoff report shows the separation audit, the
annual owner cash flow required by the dated share price, and the filing
disclosure that would trigger a review. Each successful spinoff run saves
`decision_tracker.json` in its dated run folder and compares the filing evidence
with the previous snapshot in the same run root.

For an offline check, start the same report page with the saved MSG Rangers
and Apple team folders configured as shown in the
[demo walkthrough](PRODUCT_MANUAL.md#saved-evidence-demo). Run **MSGR** from saved
evidence, enter **3** in the hypothetical cost field, and select **Verify
offline replay**. The saved MSGR close of **$270.93** and **12.077 million**
diluted shares imply a hurdle of **$490.8 million** per year under the low case.
The filed annual basis is **−$25.087 million**. The **$3 million** example
leaves the reported figures in place and writes `hypothetical_scenario.json`.

The original factor preregistration stays in `runs/factor_check`. The v2
method starts after the last scoring input was available, uses matching SPY
close dates, and shows pending or empty results. Run it with
`python factor_check.py run` from the locked environment. The
[manual](PRODUCT_MANUAL.md#prospective-factor-check) gives the evidence schema
and current limits.


The join statement above describes pipeline and guard joins: the seeker writes the registry for the deterministic picker, the agent team writes its run files for the worksheet, and the assembler quotes the guarded worksheet. The factor-check feature is a separate fixed-file evaluation and never changes production factor rules.

Roles:

- Zainab — Integration and live-record lead: owns the starting agent desk, connects the team’s tools under one command, and maintains the final live record and submission evidence.
- Ansh — Verification and evidence lead: checks report claims against SEC filings, runs the clean and seeded-error verification tests, and records the resulting marks.
- Krishmi — Seeker and valuation lead: manages the factor definitions and spinoff screen, runs the investor worksheet, and documents the valuation assumptions and results.

Local Purdue GenAI runs for AAPL, WMT, and MSGR produced joined reports and passed the worksheet checks. The Verifier still flagged some claims as wrong or unsupported. MSGR used the matching annual Form 10 basis for its valuation. The saved screen has no ranked names, and the prospective factor check has zero completed comparisons.

The earlier OpenAI quota failures and saved fallbacks remain part of the [Checkpoint 3 evidence](CHECKPOINT3_SUBMISSION.md). Ansh’s [MATW review](MATW_REVIEW_ANSH_COMPLETED.md) records that the report was committed within 24 hours of filing. The pre-reaction view time was uncaptured. The Costco WRDS/CRSP analysis covers eight events through the subscribed data cutoff of December 31, 2025.

## Secret handling

API keys and vendor credentials belong only in a local `.env` file. The repository ignores `.env`, raw licensed-vendor data, and local exports. `.env.example` contains placeholders only.

## Session 1 environment check

Create a local `.env` from `.env.example`, add your real values, and run:

```bash
python check_env.py
```

The program confirms that the required variables are present. It does not print
either API key or the SEC user-agent value. It uses only the Python standard
library.

## Seven-step SEC desk and four research roles

Install the dependencies and configure the local `.env` as shown above. The complete desk runs seven
deterministic SEC-data steps. It then runs four separate model roles based on
Francis and Zhang (2026), Figure 1: Research Analyst, Financial Analyst,
Investment Advisor, and Strategy Manager.

Run the desk with one primary ticker, one or more peer tickers, and the current share price:

```bash
python equity_research_data.py TICKER --peers PEER1 PEER2 PEER3 --price 123.45
```

The default models are `gpt-6-astra` for OpenAI, `gemini-3.1-flash-lite` for Gemini, and `gpt-oss:120b` for Purdue GenAI. To pick another model that supports structured output from your selected provider, add `--model MODEL_NAME`.

Each role receives one JSON object with `task`, `context`, and `expected_output`. The Financial Analyst receives deterministic arithmetic from the Python calculator and can request one additional calculator pass. The Strategy Manager checks the five required report parts, returns each failing part to its responsible role no more than once, and saves `equity_research_report.md` in the timestamped run folder.

The report starts with the filings and accession numbers, followed by the run time. The program prints each role name when its model call starts and prints the final report path.

## Lab 04 fixed agent-team graph

Labs 04 and 05 are in [`equity_research_team`](equity_research_team/). It uses CrewAI
Flows to run the seven steps, the four roles, and a mandatory Verifier in a fixed
code-defined order. The Verifier supports `--verify-only` for saved runs and has
offline deterministic tests for the seeded diluted-EPS error, the invented revenue-growth
error, and the clean 11-claim Costco report. The seeded-error proof is an offline
deterministic verifier proof using saved SEC evidence; it is not a live model run. See
[`LAB04_SUBMISSION.md`](LAB04_SUBMISSION.md) for the rubric evidence and exact
commands. Lab 05 adds the 3 required Insight checks and a local page that streams
the fixed node order and displays the verified report.

The Microsoft Lab 05 fallback report is in
[`runs/MICROSOFT_CORP_2026-11-02_15-42-54/fallback_report.md`](runs/MICROSOFT_CORP_2026-11-02_15-42-54/fallback_report.md).
It is a fallback, not a live run. Ansh confirmed both Microsoft partner claim
checks as PASS: FY27 Q1 GAAP total revenue of $92.279 billion and GAAP diluted
EPS of $4.92. The Microsoft report records both marks. The UI command is
`cd equity_research_team && UV_CACHE_DIR=/tmp/equity-research-team-uv-cache uv run page`.

This is a learning exercise, not financial advice.
AI assistance: OpenAI Codex, Google Antigravity, and Orca. The Checkpoint 3 page labels automated audits and pending human checks. It does not represent automated checks as teammate review.

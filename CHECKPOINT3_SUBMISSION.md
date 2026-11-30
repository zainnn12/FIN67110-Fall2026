# Checkpoint 3 — Three Musketeers

Zainab, Ansh, and Krishmi

Our client is a long-term individual investor seeking capital appreciation, with moderate risk tolerance and a preference for evidence-based recommendations supported by SEC filings and transparent valuation assumptions.

## Desk design

```mermaid
flowchart TD
  UI[Local web page] -->|subprocess| Desk[One-desk command]
  CLI[Terminal] --> Desk
  Desk -->|screen| Seeker[Seeker]
  Seeker -->|saved registry| Picker[Deterministic picker]
  Picker -->|selected ticker| Team[Agent team]
  Desk -->|direct ticker| Team
  Team -->|saved run files| Verifier[Verifier]
  Team -->|saved run files| Worksheet[Valuation worksheet]
  Verifier -->|saved marks| Hook[Evidence hook]
  Worksheet -->|saved worksheet| Hook
  Hook -->|guarded outputs| Report[Final report assembler]
  Desk -->|saved files only| Replay[Replay]
  UI -->|saved files only| Fallback[Fallback report and worksheet]
```

- **Command join** — The web page starts the same `one_desk.py run` command used in the terminal.
- **Code join** — `one_desk.py` sends the direct or screen-selected ticker to the agent team in a fixed sequence.
- **File join** — The picker reads the Seeker registry. The verifier and worksheet read the saved agent run. The hook checks numeric claims against the saved outputs, and the assembler reads the guarded outputs. Replay and the web fallback read saved files only.

## Team-owned factor check

The team sets each factor’s definition, direction, weight, point rule, and evaluation window before observing returns. The check records each comparison and reports the hit rate. The saved sample has zero comparisons, so factor validation remains pending.

## Team roles

- **Zainab** integrates the desk under one command and maintains the live record and submission evidence.
- **Ansh** verifies report claims against SEC filings and records review results.
- **Krishmi** maintains factor definitions and the spinoff screen and recomputes worksheet values.

## Live record so far

| Ticker | Release | EDGAR Accepted time | Report commit time | Within 24 hours? | Permanent GitHub evidence |
|---|---|---|---|---|---|
| MATW | Fourth-quarter and fiscal-year 2026 earnings, period ended September 30, 2026 | November 20, 2026, 08:22:14 EST (UTC−05:00) | November 20, 2026, 22:52:13 EST (UTC−05:00) | Yes | [MATW live report](https://github.com/zainnn12/FIN67110-Fall2026/blob/bda922d626e4c59cd0ba1129063360731b01e421/runs/live/MATW_TEAM_WORKSHEET_FINAL/MATW_LIVE_REPORT.md) |

The 24-hour result records only the elapsed time from EDGAR acceptance to the report commit.

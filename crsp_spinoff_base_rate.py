"""Build a 12-month spinoff base rate from reviewed events and CRSP CSV exports."""

from __future__ import annotations

import argparse
import csv
import json
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path


BENCHMARK = "CRSP US value-weighted total return (VWRETD)"
OUTPUT = Path(__file__).resolve().parent / "runs/wrds/spinoff_base_rate.json"


def unavailable_base_rate() -> dict:
    return {
        "status": "unavailable", "benchmark": BENCHMARK, "horizon_months": 12,
        "reason": "No reviewed CRSP cohort with completed return windows is available for this report.",
    }


def _returns(path: Path, *, securities: bool) -> dict:
    rows = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"date", "total_return", "permno"} if securities else {"date", "total_return"}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError(f"{path.name} requires columns {', '.join(sorted(required))}.")
        for row in reader:
            session = date.fromisoformat(row["date"])
            key = (int(row["permno"]), session) if securities else session
            if key in rows:
                raise ValueError(f"{path.name} contains duplicate observations.")
            value = row["total_return"].strip()
            change = Decimal(value) if value else None
            if change is not None and (not change.is_finite() or change < -1):
                raise ValueError(f"{path.name} has a return outside the valid range.")
            rows[key] = change
    return rows


def _compound(returns: list[Decimal]) -> Decimal:
    value = Decimal(1)
    for change in returns:
        value *= 1 + change
    return value - 1


def calculate_base_rate(cohort: dict, stock_file: Path, benchmark_file: Path) -> dict:
    """Compare total returns from the first eligible close through its anniversary."""
    through = date.fromisoformat(cohort["through_date"])
    if cohort.get("benchmark") != "VWRETD":
        raise ValueError("Use the named CRSP VWRETD total-return benchmark.")
    stocks = _returns(stock_file, securities=True)
    benchmark = _returns(benchmark_file, securities=False)
    if not benchmark or max(benchmark) > through:
        raise ValueError("Benchmark observations must be dated on or before the cohort cutoff.")
    sessions = sorted(benchmark)
    outcomes = []
    seen = set()
    for event in cohort["events"]:
        permno = int(event["permno"])
        if permno in seen:
            raise ValueError("A security can enter the cohort only once.")
        seen.add(permno)
        ticker = event["ticker"]
        accession = event["accession"]
        if not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession):
            raise ValueError("Every event requires a reviewed SEC filing accession.")
        distribution = date.fromisoformat(event["distribution_date"])
        entry = date.fromisoformat(event["first_regular_close"])
        if entry <= distribution:
            raise ValueError("The first eligible close must be after the distribution date.")
        anniversary = entry.replace(year=entry.year + 1, day=28 if (entry.month, entry.day) == (2, 29) else entry.day)
        detail = {"ticker": ticker, "permno": permno, "accession": accession, "entry": entry.isoformat()}
        if through < anniversary:
            outcomes.append({**detail, "status": "pending", "reason": "The return window is incomplete at the data cutoff."})
            continue
        window = [session for session in sessions if entry < session <= anniversary]
        if entry not in benchmark or not window or anniversary > sessions[-1]:
            outcomes.append({**detail, "status": "missing", "reason": "The benchmark export does not cover the full window."})
            continue
        delisted = date.fromisoformat(event["delisted_on"]) if event.get("delisted_on") else None
        if delisted and delisted <= entry:
            raise ValueError("Delisting must follow the eligible close.")
        stock_window = [session for session in window if not delisted or session <= delisted]
        returns = [stocks.get((permno, session)) for session in stock_window]
        benchmark_returns = [benchmark[session] for session in window]
        if (delisted and delisted <= window[-1]
                and (delisted not in stock_window or event.get("delisting_return_included") is not True)):
            outcomes.append({**detail, "status": "missing", "reason": "A reviewed total return through delisting is required."})
        elif ((permno, entry) not in stocks or not stock_window
              or any(value is None for value in [*returns, *benchmark_returns])):
            outcomes.append({**detail, "status": "missing", "reason": "The export has missing matched daily total returns."})
        else:
            security = _compound(returns)
            market = _compound(benchmark_returns)
            outcomes.append({
                **detail, "status": "complete", "end": window[-1].isoformat(),
                "total_return": str(security), "benchmark_return": str(market), "beat_benchmark": security > market,
            })
    complete = [row for row in outcomes if row["status"] == "complete"]
    beaten = sum(row["beat_benchmark"] for row in complete)
    return {
        "status": "available" if complete else "unavailable",
        "benchmark": BENCHMARK, "horizon_months": 12, "through_date": through.isoformat(),
        "completed": len(complete), "beaten": beaten, "rate": beaten / len(complete) if complete else None,
        "pending": sum(row["status"] == "pending" for row in outcomes),
        "missing": sum(row["status"] == "missing" for row in outcomes),
        "first_entry": min((row["entry"] for row in complete), default=None),
        "last_endpoint": max((row["end"] for row in complete), default=None),
        "reason": "" if complete else "The reviewed cohort has no complete matched 12-month return windows.",
        "outcomes": outcomes,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cohort", type=Path, required=True)
    parser.add_argument("--stocks", type=Path, required=True, help="CRSP daily total returns by PERMNO.")
    parser.add_argument("--benchmark", type=Path, required=True, help="CRSP daily VWRETD total returns.")
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    try:
        cohort = json.loads(args.cohort.read_text(encoding="utf-8"))
        result = calculate_base_rate(cohort, args.stocks, args.benchmark)
    except (OSError, KeyError, TypeError, ValueError, InvalidOperation) as exc:
        parser.error(str(exc))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.output.with_suffix(".tmp")
    temporary.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    temporary.replace(args.output)
    print(f"CRSP base rate: {result['status']} ({result['beaten']} of {result['completed']} completed).")


if __name__ == "__main__":
    main()

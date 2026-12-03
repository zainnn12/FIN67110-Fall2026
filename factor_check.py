#!/usr/bin/env python3
"""Prospective close-to-close check with a versioned, frozen method."""
import argparse
import hashlib
import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
DEFAULT_OUT = ROOT / "runs/factor_check"
V1 = DEFAULT_OUT / "factor_preregistration.json"
V2 = DEFAULT_OUT / "factor_preregistration_v2.json"
EASTERN = ZoneInfo("America/New_York")
sys.path.insert(0, str(ROOT / "skills/spinoff-seeker/scripts"))


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def timestamp(value):
    result = datetime.fromisoformat(value)
    if result.utcoffset() is None:
        raise ValueError("Use timestamps with an explicit time zone.")
    return result


def eligible_session(available_at, sessions):
    return next((idx for idx, session in enumerate(sessions)
                 if timestamp(session["closed_at"]) > available_at), None)


def evaluate(plan, observations, benchmark):
    from seeker import score_record

    enrolled_after = timestamp(plan["preregistered_at"]).astimezone(EASTERN).date()
    sessions = sorted(benchmark, key=lambda row: timestamp(row["closed_at"]))
    dates = [date.fromisoformat(row["date"]) for row in sessions]
    if any(timestamp(row["closed_at"]).astimezone(EASTERN).date() != day
           for row, day in zip(sessions, dates)):
        raise ValueError("Benchmark close timestamps must agree with their New York session dates.")
    if dates != sorted(set(dates)):
        raise ValueError("Benchmark must contain one regular close per ordered trading session.")
    output = []
    seen = set()
    for observation in observations:
        distribution = date.fromisoformat(observation["distribution_date"])
        key = (observation["ticker"], distribution)
        if key in seen:
            raise ValueError("Supply one frozen observation per ticker and distribution.")
        seen.add(key)
        if distribution <= enrolled_after:
            continue
        row = {"ticker": key[0], "distribution_date": str(distribution), "status": "pending scoring inputs"}
        output.append(row)
        inputs = observation.get("factor_inputs") or {}
        available = observation.get("available_at") or {}
        fields = ("relative_company_size_ratio", "price_decline_percent", "distinct_qualifying_insiders")
        frozen_at = observation.get("frozen_at")
        if not frozen_at or any(inputs.get(key) is None or not available.get(key) for key in fields):
            continue
        timestamps = {key: timestamp(available[key]) for key in fields}
        if timestamps[fields[2]].astimezone(EASTERN).date() <= distribution + timedelta(days=30):
            continue
        day20_closed_at = observation.get("day20_closed_at")
        if not day20_closed_at or timestamps[fields[1]] < timestamp(day20_closed_at):
            continue
        if timestamp(frozen_at) < max(timestamps.values()):
            continue
        entry_floor = max(timestamps.values())
        scored = score_record({"factor_inputs": inputs, "stage": "in_window"},
                              {"factors": plan["factor_definitions"]})
        score = Decimal(scored["total_score"])
        row.update(status="pending forward closes", score=str(score), eligible_after=entry_floor.isoformat(),
                   predicts_positive=score >= Decimal(plan["positive_score_minimum"]))
        start = eligible_session(entry_floor, sessions)
        if start is None:
            continue
        row["entry_date"] = str(dates[start])
        if timestamp(frozen_at) >= timestamp(sessions[start]["closed_at"]):
            row["status"] = "ineligible: score was not frozen before entry"
            continue
        end = start + plan["holding_sessions"]
        if end >= len(sessions):
            continue
        row["exit_date"] = str(dates[end])
        closes = observation.get("regular_closes") or {}
        endpoints = (closes.get(row["entry_date"]), closes.get(row["exit_date"]),
                     sessions[start].get("close"), sessions[end].get("close"))
        if None in endpoints:
            continue
        values = list(map(lambda value: Decimal(str(value)), endpoints))
        if any(not value.is_finite() or value <= 0 for value in values):
            continue
        issuer_start, issuer_end, spy_start, spy_end = values
        issuer_return = issuer_end / issuer_start - 1
        spy_return = spy_end / spy_start - 1
        row.update(status="complete", return_value=str(issuer_return), benchmark_return=str(spy_return),
                   positive_excess=issuer_return > spy_return)
    complete = [row for row in output if row["status"] == "complete"]
    pending = sum(row["status"].startswith("pending") for row in output)
    ineligible = len(output) - len(complete) - pending
    predictions = [row for row in complete if row["predicts_positive"]]
    positives = sum(row["positive_excess"] for row in complete)
    hits = sum(row["positive_excess"] for row in predictions)
    return {
        "method_version": plan["version"], "preregistered_at": plan["preregistered_at"],
        "sample_size": len(complete), "positive_predictions": len(predictions), "hits": hits,
        "positive_outcomes": positives, "pending_count": pending, "ineligible_count": ineligible,
        "hit_rate": str(Decimal(hits) / len(predictions)) if predictions else None,
        "base_rate": str(Decimal(positives) / len(complete)) if complete else None,
        "status": "complete outcomes available" if complete else "outcomes pending" if pending else "empty prospective sample",
        "comparisons": output,
    }


def render_table(result):
    lines = ["## Prospective factor check (v2)", "", f"Status: {result['status']}.",
             f"Completed sample: {result['sample_size']}. Pending: {result['pending_count']}. Ineligible: {result['ineligible_count']}.",
             f"Positive predictions in completed sample: {result['positive_predictions']}.",
             f"Hit rate: {result['hit_rate'] if result['hit_rate'] is not None else 'uncomputed'}.",
             f"Same-sample base rate: {result['base_rate'] if result['base_rate'] is not None else 'uncomputed'}."]
    for row in result["comparisons"]:
        lines.append(f"- {row['ticker']}: {row['status']}. Entry {row.get('entry_date', 'pending')}, exit {row.get('exit_date', 'pending')}.")
    return "\n".join(lines) + "\n"


def save_v2_report(output, observations=None, benchmark=None):
    plan = load(V2)
    if hashlib.sha256(V1.read_bytes()).hexdigest() != plan["supersedes_sha256"]:
        raise ValueError("The original factor preregistration changed.")
    observations = observations if observations is not None else DEFAULT_OUT / "observations_v2.json"
    benchmark = benchmark if benchmark is not None else DEFAULT_OUT / "spy_regular_closes_v2.json"
    result = evaluate(plan, load(observations) if observations.is_file() else [],
                      load(benchmark) if benchmark.is_file() else [])
    output.mkdir(parents=True, exist_ok=True)
    (output / "factor_check_v2.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    (output / "factor_check_v2.md").write_text(render_table(result), encoding="utf-8")
    return result


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("run", "hit-rate"):
        command = commands.add_parser(name)
        command.add_argument("--observations", type=Path)
        command.add_argument("--benchmark", type=Path)
        command.add_argument("--registry", type=Path, help="Legacy registry argument. V2 requires timestamped observations.")
        command.add_argument("--output", type=Path, default=DEFAULT_OUT)
    commands.add_parser("preregister")
    args = parser.parse_args()
    if args.command == "preregister":
        print(V2)
        return 0
    print(render_table(save_v2_report(args.output, args.observations, args.benchmark)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

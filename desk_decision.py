"""File-based checks and valuation scenarios for a joined desk report."""

from __future__ import annotations

import json
import re
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from math import isfinite
from pathlib import Path
from random import Random

from crsp_spinoff_base_rate import BENCHMARK, OUTPUT as CRSP_BASE_RATE_FILE, unavailable_base_rate
from equity_research_data import (
    RELEASE_INCOME_STATEMENT_RE, VALUATION_FACT_KEYS, _release_metric_pair,
    _release_quarter_headers, _release_row_label,
)


WORKSPACE = Path(__file__).resolve().parent
ASSUMPTIONS_FILE = WORKSPACE / "skills/spinoff-worksheet/probabilistic_assumptions.json"
CASH_FLOW_FIELDS = VALUATION_FACT_KEYS
ADVISOR_HEADING = re.compile(r"(?im)^#{1,6}\s+(?:\d+\.\s*)?Investment Recommendation\s*$")
ACCESSION = re.compile(r"\b\d{10}-\d{2}-\d{6}\b")
CITATION_LINES = re.compile(
    r"\b(?:L\s*|lines?\s+)(\d+)(?:\s*(?:-|to)\s*(?:L\s*)?(\d+))?\b", re.I
)
INCOME_MEASURES = {
    "operating_income": (
        "GAAP operating income", re.compile(r"^(?:GAAP\s+)?(?:Operating income|Income from operations)(?:\s*\([a-z0-9]+\))*$", re.I),
        re.compile(r"\b(?:operating[- ]income|income from operations)\b", re.I),
    ),
    "attributable_net_income": (
        "GAAP net income attributable to the company",
        re.compile(r"^Net (?:income|earnings) attributable to (?!noncontrolling|minority)[^|]+$", re.I),
        re.compile(r"\bnet (?:income|earnings) attributable to (?!noncontrolling|minority)", re.I),
    ),
    "net_income": (
        "GAAP net income", re.compile(r"^(?:GAAP\s+)?Net (?:income|earnings)$", re.I),
        re.compile(r"\bnet (?:income|earnings)\b(?!\s+attributable)", re.I),
    ),
}
ADVISOR_VIEWS = {"Buy", "Hold", "Sell"}
INCOMPATIBLE_OPERATING_MEASURE = re.compile(
    r"\b(?:adjusted|non[- ]GAAP|(?:nine|twelve) months?|year.to.date|YTD|operating margin|full.year|fiscal year)\b", re.I
)


def read_record(path: Path) -> dict:
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return record if isinstance(record, dict) else {}


def decimal_value(value) -> Decimal | None:
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        return None
    return result if result.is_finite() and abs(result) <= Decimal("1e18") else None


def without_advisor_report(report: str) -> str:
    """Present the advisor's conclusion through the evidence check panel."""
    heading = ADVISOR_HEADING.search(report)
    if not heading:
        return report
    remainder = report[heading.end():]
    next_section = re.search(r"(?m)^#{1,2}\s+(?!Investment Recommendation\b)\S.*$", remainder)
    return report[:heading.start()] + (remainder[next_section.start():] if next_section else "")


def _advisor_lines(report: str) -> tuple[str, str]:
    heading = ADVISOR_HEADING.search(report)
    if not heading:
        return "", ""
    body = report[heading.end():].replace("**", "")
    fields = {}
    for match in re.finditer(r"(?im)^\s*(Recommendation|Deciding number):\s*([^\n]+)$", body):
        fields.setdefault(match[1].lower(), match[2].strip())
    return fields.get("recommendation", ""), fields.get("deciding number", "")


def _quarterly_income_rows(
    lines: list[str], expected_periods: list[str], *, consolidated_only: bool = False,
    measure: str = "operating_income",
) -> list[dict]:
    label, row_label, _ = INCOME_MEASURES[measure]
    headers = _release_quarter_headers(lines)
    rows = []
    for index, line in enumerate(lines):
        if not row_label.fullmatch(_release_row_label(line)):
            continue
        if consolidated_only:
            headings = lines[max(0, index - 25):index]
            statement = next((i for i in range(len(headings) - 1, -1, -1)
                              if RELEASE_INCOME_STATEMENT_RE.search(headings[i])), None)
            if statement is None or any(
                re.search(r"\b(?:reconciliation|segment information)\b", heading, re.I)
                for heading in headings[statement + 1:] if "|" not in heading
            ):
                continue
        pair = _release_metric_pair(lines, index, headers, monetary_total=True)
        if not pair or not pair.period_ends or not pair.unit or pair.prior <= 0:
            continue
        periods = [period.isoformat() for period in pair.period_ends]
        if expected_periods and periods != expected_periods:
            continue
        growth = (pair.current - pair.prior) / pair.prior * 100
        rows.append({
            "line": index + 1, "quote": line, "periods": periods, "unit": f"USD {pair.unit}s",
            "current": str(pair.current), "prior": str(pair.prior), "growth_percent": str(growth),
            "measure": measure, "measure_label": label,
        })
    return rows


def quarterly_deciding_evidence(team_dir: Path) -> dict:
    """Prefer GAAP operating income, then net income, for the same release quarters."""
    evidence = read_record(team_dir / "quarterly_release_evidence.json")
    periods = (evidence.get("resolved") or {}).get("period_ends") or []
    if len(periods) != 2:
        return {}
    documents = read_record(team_dir / "manifest.json").get("documents", [])
    candidates: dict[str, list[dict]] = {measure: [] for measure in INCOME_MEASURES}
    for document in documents:
        if not isinstance(document, dict):
            continue
        label = str(document.get("label") or "")
        accession = str(document.get("accession_number") or "")
        if not label.startswith("8-K_EX-") or not ACCESSION.fullmatch(accession) or accession != evidence.get("release_accession"):
            continue
        path = (team_dir / str(document.get("text_file") or "")).resolve()
        if path.parent != team_dir.resolve() or not path.is_file():
            continue
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        for measure, matches in candidates.items():
            rows = _quarterly_income_rows(lines, periods, consolidated_only=True, measure=measure)
            matches.extend({**row, "accession": accession, "source_url": document.get("source_url", "")} for row in rows)
    return next((rows[0] for rows in candidates.values() if len(rows) == 1), {})


def _cited_income_measure(source: str) -> str | None:
    matches = [key for key, (_, _, phrase) in INCOME_MEASURES.items() if phrase.search(source)]
    return matches[0] if len(matches) == 1 else None


def _check_advisor_record(team_dir: Path, evidence: dict) -> dict:
    """Check the saved advisor's figure and amounts, then cite the actual row."""
    if not evidence:
        return {}
    output = read_record(team_dir / "nodes" / "04_investment_advisor_output.json")
    view = output.get("recommendation")
    source = str(output.get("deciding_number_source", "")).translate(str.maketrans("‑–—−", "----"))
    claim = decimal_value(str(output.get("deciding_number", "")).strip().removesuffix("%").strip())
    if (not isinstance(view, str) or view not in ADVISOR_VIEWS
            or claim is None or claim.as_tuple().exponent < -8
            or evidence["accession"] not in source
            or _cited_income_measure(source) != evidence["measure"]
            or INCOMPATIBLE_OPERATING_MEASURE.search(source)):
        return {}
    amounts = {
        decimal_value(value.replace(",", ""))
        for value in re.findall(r"(?<![\w.-])-?\d[\d,]*(?:\.\d+)?", source)
    }
    growth = Decimal(evidence["growth_percent"])
    if (not {Decimal(evidence["current"]), Decimal(evidence["prior"])} <= amounts
            or growth.quantize(Decimal(1).scaleb(claim.as_tuple().exponent), rounding=ROUND_HALF_UP) != claim):
        return {}
    return {
        "status": "deciding number supported", "recommendation": view,
        "reason": "The saved advisor's two quarterly amounts and growth rate agree with the consolidated GAAP earnings-release row.",
        "accession": evidence["accession"], "claimed_percent": str(claim),
        "line_start": evidence["line"], "line_end": evidence["line"], "evidence": evidence,
    }


def recommendation_check(team_dir: Path, report: str) -> dict:
    recommendation, deciding = _advisor_lines(report)
    release_row = quarterly_deciding_evidence(team_dir)
    result = {"status": "withheld", "quarterly_deciding_evidence": release_row}

    def withheld(reason: str) -> dict:
        checked = _check_advisor_record(team_dir, release_row)
        if checked and (recommendation not in ADVISOR_VIEWS or recommendation == checked["recommendation"]):
            return checked
        return {**result, "reason": reason}

    if recommendation not in ADVISOR_VIEWS or not deciding:
        return withheld("The advisor did not provide a reproducible Buy, Hold, or Sell view with a matching quarterly deciding figure.")
    source = deciding.translate(str.maketrans("‑–—−", "----"))
    measure = _cited_income_measure(source)
    if (measure is None or not re.search(r"\b(?:growth|YoY|year over year)\b", source, re.I)
            or INCOMPATIBLE_OPERATING_MEASURE.search(source)):
        return withheld("The deciding figure needs year-over-year growth in reported quarterly GAAP operating income or net income.")
    number = re.match(r"^([+-]?\d+(?:\.\d+)?)\s*%?", source)
    claim = decimal_value(number[1]) if number else None
    accession = ACCESSION.search(source)
    citation = CITATION_LINES.search(source)
    if claim is None or claim.as_tuple().exponent < -8 or not accession or not citation:
        return withheld("The deciding number needs an exact saved filing accession and line reference.")
    start, end = int(citation[1]), int(citation[2] or citation[1])
    result.update({"claimed_percent": str(claim), "accession": accession[0], "line_start": start, "line_end": end})
    manifest = read_record(team_dir / "manifest.json")
    documents = [
        doc for doc in manifest.get("documents", [])
        if isinstance(doc, dict) and doc.get("accession_number") == accession[0]
        and (doc.get("label") in {"10-Q", "10-K"} or str(doc.get("label", "")).startswith("8-K_EX-"))
    ]
    if len(documents) != 1:
        return withheld("The citation does not identify one saved periodic filing or earnings-release exhibit.")
    path = (team_dir / str(documents[0].get("text_file", ""))).resolve()
    if path.parent != team_dir.resolve() or not path.is_file():
        return withheld("The cited filing text is missing from the saved run.")
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    if not 1 <= start <= end <= len(lines) or end - start >= 40:
        return withheld("The citation needs a valid range of at most 40 saved filing lines.")
    quarterly = read_record(team_dir / "quarterly_release_evidence.json").get("resolved") or {}
    expected = quarterly.get("period_ends") or []
    if len(expected) != 2:
        return withheld("The run has no independently identified pair of reporting quarters.")
    rows = _quarterly_income_rows(
        lines, expected, consolidated_only=str(documents[0].get("label", "")).startswith("8-K_EX-"), measure=measure,
    )
    precision = Decimal(1).scaleb(claim.as_tuple().exponent)
    cited = [row for row in rows if start <= row["line"] <= end]
    matching = [
        row for row in rows
        if Decimal(row["growth_percent"]).quantize(precision, rounding=ROUND_HALF_UP) == claim
    ]
    if len(cited) == 1 and cited[0] in matching:
        return {**result, "status": "deciding number supported", "recommendation": recommendation,
                "reason": "The cited GAAP row and reporting periods reproduce the deciding number.",
                "evidence": cited[0]}
    if len(matching) == 1:
        result["possible_source"] = matching[0]
    if cited:
        return withheld("The cited quarterly income row does not reproduce the deciding number.")
    return withheld("The cited lines do not contain the stated GAAP income measure for the matching quarters.")


def _annual_inputs(facts: dict) -> dict:
    entries = {}
    annual = facts.get("annual_valuation_facts") or facts.get("facts") or {}
    for key in CASH_FLOW_FIELDS:
        measure = annual.get(key) or {}
        fact = measure.get("current") or {}
        if fact.get("form") != "10-K":
            return {}
        entries[key] = {
            "tag": measure.get("tag"), "unit": measure.get("unit"), "value": fact.get("val"),
            "accession": fact.get("accn"), "period_start": fact.get("start"), "period_end": fact.get("end"),
        }
    return entries


def valuation_basis(worksheet: dict, facts: dict, *, spinoff: bool) -> tuple[dict, str]:
    inputs = (worksheet.get("inputs") or {}) if spinoff else _annual_inputs(facts)
    basis = worksheet.get("source_basis") if spinoff else "Reported annual Form 10-K"
    elements = [inputs.get(key, {}) for key in CASH_FLOW_FIELDS]
    values = [decimal_value(item.get("value")) for item in elements]
    if not basis or any(value is None for value in values):
        return {}, "Comparable full-year earnings, depreciation, capital spending, or diluted shares are missing."
    identity = {(item.get("accession"), item.get("period_start"), item.get("period_end")) for item in elements}
    if len(identity) != 1 or [item.get("unit") for item in elements] != ["USD", "USD", "USD", "shares"]:
        return {}, "The inputs do not share a filing, reporting period, and compatible units."
    accession, start, end = next(iter(identity))
    try:
        duration = (date.fromisoformat(end) - date.fromisoformat(start)).days
    except (ValueError, TypeError):
        duration = 0
    if not accession or not 360 <= duration <= 372:
        return {}, "The cash-flow basis needs a cited full-year period."
    earnings, depreciation, capex, shares = values
    cash_flow = earnings + depreciation - abs(capex)
    if shares <= 0 or cash_flow <= 0:
        return {}, "The current steady-growth model requires positive annual owner cash flow and diluted shares."
    return {
        "name": basis, "accession": accession, "start": start, "end": end,
        "cash_flow": str(cash_flow), "shares": str(shares), "inputs": {key: inputs[key] for key in CASH_FLOW_FIELDS},
    }, ""


def _simulation_inputs(config: dict) -> tuple[int, int, list[list[float]]]:
    seed, count = config.get("seed"), config.get("draws")
    if type(seed) is not int or type(count) is not int or not 100 <= count <= 20_000:
        raise ValueError("Use an integer seed and 100 to 20,000 draws.")
    ranges = []
    for key in ("cash_flow_multiplier", "growth_rate", "required_return"):
        triple = [float(value) for value in config[key]]
        if len(triple) != 3 or not all(isfinite(v) for v in triple) or sorted(triple) != triple:
            raise ValueError(f"Set ordered low, most-likely, and high inputs for {key}.")
        ranges.append(triple)
    cash, growth, required = ranges
    if not (0 < cash[0] <= cash[-1] <= 10 and -1 < growth[0] <= growth[-1] < 1
            and 0 < required[0] <= required[-1] <= 1 and required[0] - growth[-1] >= .01 - 1e-12):
        raise ValueError("Cash-flow multipliers must be positive and required returns must clear growth by at least one percentage point.")
    return seed, count, ranges


def _values(basis: dict, inputs: tuple[int, int, list[list[float]]]) -> list[float]:
    seed, count, (cash, growth, required) = inputs
    generator = Random(seed)
    base = float(Decimal(basis["cash_flow"]) / Decimal(basis["shares"]))
    values = []
    for _ in range(count):
        flow = generator.triangular(cash[0], cash[2], cash[1])
        g = generator.triangular(growth[0], growth[2], growth[1])
        r = generator.triangular(required[0], required[2], required[1])
        values.append(round(base * flow * (1 + g) / (r - g), 2))
    return sorted(values)


def _distribution(values: list[float], price: float) -> dict:
    count = len(values)
    above = sum(value > price for value in values)
    return {
        "above_price": above, "probability_above_price": above / count, "values": values,
        **{label: round(values[int(q * (count - 1))], 2)
           for label, q in (("p10", .1), ("median", .5), ("p90", .9))},
    }


def prior_valuation(run_dir: Path, ticker: str, basis: dict) -> dict:
    """Select a completed, earlier snapshot on the same valuation basis."""
    for candidate in sorted(run_dir.parent.glob("DESK_*/decision_analysis.json"), reverse=True):
        if candidate.parent.name >= run_dir.name or not (candidate.parent / "run_manifest.json").is_file():
            continue
        saved = read_record(candidate).get("valuation") or {}
        old = saved.get("basis") or {}
        cash_flow, shares = decimal_value(old.get("cash_flow")), decimal_value(old.get("shares"))
        if (saved.get("status") == "available" and saved.get("ticker") == ticker
                and cash_flow is not None and shares is not None and cash_flow > 0 and shares > 0
                and old.get("name") == basis["name"] and old.get("accession") != basis["accession"]
                and old.get("end", "") <= basis["end"]):
            return old
    return {}


def probabilistic_valuation(
    ticker: str, worksheet: dict, facts: dict, *, spinoff: bool, run_dir: Path, config: dict | None = None,
) -> dict:
    def withheld(reason: str) -> dict:
        return {"ticker": ticker, "status": "withheld", "reason": reason}

    basis, issue = valuation_basis(worksheet, facts, spinoff=spinoff)
    if issue:
        return withheld(issue)
    price = decimal_value(worksheet.get("last_eligible_close_usd"))
    price_date = worksheet.get("price_date")
    if price is None or price <= 0 or not price_date:
        return withheld("A positive dated market close is required for the price comparison.")
    try:
        dated_price = date.fromisoformat(price_date)
        dated_basis = date.fromisoformat(basis["end"])
        if dated_price <= dated_basis:
            return withheld("The market close needs to follow the period used for the valuation.")
        config = read_record(ASSUMPTIONS_FILE) if config is None else config
        inputs = _simulation_inputs(config)
    except (KeyError, ValueError, TypeError, OverflowError) as exc:
        return withheld(f"The valuation inputs could not be used. {exc}")

    values = _values(basis, inputs)
    old = prior_valuation(run_dir, ticker, basis)
    previous = _values(old, inputs) if old else []
    result = {
        "ticker": ticker, "status": "available", "price": float(price), "price_date": price_date,
        "basis": basis, "assumptions": config,
        "current": _distribution(values, float(price)),
    }
    if previous:
        result["previous"] = {"basis": old, **_distribution(previous, float(price))}
    return result


def historical_base_rate(run_dir: Path) -> dict:
    saved = read_record(CRSP_BASE_RATE_FILE)
    through = saved.get("through_date", "")
    if saved.get("benchmark") != BENCHMARK or not through or through > run_dir.name[5:15]:
        return unavailable_base_rate()
    if saved.get("status") != "available" or not saved.get("completed"):
        return unavailable_base_rate()
    keys = ("status", "benchmark", "horizon_months", "through_date", "completed", "beaten",
            "rate", "pending", "missing", "first_entry", "last_endpoint")
    return {key: saved.get(key) for key in keys}


def decision_analysis(run_dir: Path, team_dir: Path, ticker: str, *, spinoff: bool) -> dict:
    """Derive the decision evidence and valuation from saved inputs only."""
    report = team_dir / "equity_research_report.md"
    if (run_dir / "filing_only.json").is_file():
        evidence = {
            "status": "withheld",
            "reason": "The analyst team did not finish, so there is no advisor view to check.",
            "quarterly_deciding_evidence": quarterly_deciding_evidence(team_dir),
        }
    else:
        evidence = recommendation_check(team_dir, report.read_text(encoding="utf-8") if report.is_file() else "")
    analysis = {
        "recommendation": evidence,
        "valuation": probabilistic_valuation(
            ticker, read_record(team_dir / "worksheet.json"), read_record(team_dir / "facts.json"),
            spinoff=spinoff, run_dir=run_dir,
        ),
        "historical_base_rate": historical_base_rate(run_dir) if spinoff else {},
    }
    if not (run_dir / "filing_only.json").is_file():
        proposals = read_record(team_dir / "nodes" / "04_investment_advisor_output.json").get("scenario_proposals")
        if proposals:
            from desk_scenarios import scenario_impacts

            analysis["scenarios"] = scenario_impacts(analysis["valuation"], proposals)
    return analysis


def client_recommendation(review: dict) -> str:
    """Put the checked deciding evidence beside the rating it supports."""
    if not review:
        return ""
    rating = review.get("recommendation")
    evidence = review.get("evidence") or {}
    if review.get("status") != "deciding number supported" or rating not in ADVISOR_VIEWS or not evidence:
        return f"## Client recommendation\n\n**Under review**\n\n{review['reason']}\n"
    current, prior = (Decimal(evidence[key]) for key in ("current", "prior"))
    this_quarter, prior_quarter = evidence["periods"]
    measure = evidence.get("measure_label", "GAAP operating income")
    unit = evidence["unit"]
    return (
        f"## Client recommendation\n\n**{rating}**\n\n"
        f"{measure} was {current:,f} {unit} for the quarter ended {this_quarter}, "
        f"compared with {prior:,f} {unit} for the quarter ended {prior_quarter}.\n\n"
        f"Source: SEC accession {review['accession']}, saved line {evidence['line']}.\n"
    )


def format_analysis_status(analysis: dict) -> str:
    recommendation = analysis["recommendation"]
    valuation = analysis["valuation"]
    lines = ["## Decision evidence and probabilistic valuation", ""]
    if recommendation["status"] == "withheld":
        lines.append("**Recommendation withheld.** " + recommendation["reason"])
    else:
        lines.append("**Deciding number supported.** " + recommendation["reason"])
    if valuation["status"] == "withheld":
        lines.append("**Probabilistic valuation withheld.** " + valuation["reason"])
    else:
        lines.append("**Probabilistic valuation available.** The saved results include values, assumptions and the dated price.")
    if historical := analysis["historical_base_rate"]:
        lines.append("**CRSP historical base rate.** " + historical.get("reason", "See the saved cohort summary."))
    lines.extend(["", "Saved results: decision_analysis.json", ""])
    return "\n".join(lines)

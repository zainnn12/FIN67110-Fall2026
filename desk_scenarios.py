"""Turn hypothetical scenario inputs and a cited valuation basis into sensitivities."""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

from desk_decision import (
    CASH_FLOW_FIELDS,
    _distribution,
    _simulation_inputs,
    _values,
    decimal_value,
    probabilistic_valuation,
    read_record,
)


MILLION = Decimal(1_000_000)
PERCENT = Decimal(100)
NUMERIC_INPUTS = {
    "cash_flow_change_pct": Decimal(50),
    "growth_shift_pp": Decimal(5),
    "required_return_shift_pp": Decimal(5),
    "annual_cash_flow_adjustment_millions": Decimal(100_000),
}


def _shifts(proposal: dict) -> dict:
    inputs = {key: decimal_value(proposal.get(key)) for key in NUMERIC_INPUTS}
    if any(value is None or abs(value) > NUMERIC_INPUTS[key] for key, value in inputs.items()):
        raise ValueError("The scenario inputs exceed the supported range.")
    return inputs


def _demo_operating_effect(proposal: dict, service_revenue: Decimal | None) -> tuple[Decimal, list[str]]:
    if driver := proposal.get("service_revenue_sensitivity"):
        volume = Decimal(driver["volume_change_pct"]) / PERCENT
        per_vehicle = Decimal(driver["revenue_per_vehicle_change_pct"]) / PERCENT
        conversion = Decimal(driver["cash_flow_conversion_pct"]) / PERCENT
        if service_revenue is None or min(volume, per_vehicle) <= -1 or not 0 <= conversion <= 1:
            raise ValueError("The service-revenue scenario needs a usable revenue basis and assumptions.")
        revenue_change = (1 + volume) * (1 + per_vehicle) - 1
        break_even = 1 / (1 + volume) - 1
        return service_revenue * revenue_change * conversion, [
            f"Vehicle volume {volume:+.0%}. Revenue per vehicle {per_vehicle:+.0%}.",
            f"Service revenue {revenue_change:+.1%} after combining the two changes.",
            f"At this volume, service revenue breaks even at a {break_even:+.1%} change in revenue per vehicle.",
            f"Assume {conversion:.0%} of the service revenue change flows through to owner cash flow.",
        ]
    if driver := proposal.get("integration_sensitivity"):
        revenue = Decimal(driver["annual_revenue_millions"])
        conversion = Decimal(driver["cash_flow_conversion_pct"]) / PERCENT
        cost = Decimal(driver["annual_after_tax_cost_millions"])
        if min(revenue, cost) < 0 or not 0 <= conversion <= 1:
            raise ValueError("The integration scenario needs usable revenue, conversion, and cost assumptions.")
        return (revenue * conversion - cost) * MILLION, [
            f"${revenue:,.0f}M of additional annual ACV revenue with {conversion:.0%} flowing through to owner cash flow.",
            f"${cost:,.0f}M of additional annual after-tax integration costs.",
        ]
    return Decimal(0), []


def scenario_impacts(
    valuation: dict, proposals: object, *, service_revenue: Decimal | None = None, saved_demo: bool = False,
) -> list[dict]:
    """Evaluate up to three proposals using the same market close, seed, and ranges."""
    if not isinstance(proposals, list):
        return []
    cards = []
    text_limits = {"title": 110, "mechanism": 420, "watch": 240}
    for proposal in proposals[:3]:
        if not isinstance(proposal, dict):
            continue
        copy = {key: proposal.get(key) for key in text_limits}
        if not all(isinstance(value, str) and value.strip() for value in copy.values()):
            continue
        card = {key: value.strip()[:text_limits[key]] for key, value in copy.items()}
        try:
            shifts = _shifts(proposal)
            adjustment, assumptions = _demo_operating_effect(proposal, service_revenue) if saved_demo else (Decimal(0), [])
        except (ArithmeticError, KeyError, ValueError, TypeError):
            continue
        flow_pct, growth_pp, return_pp, cash_adjustment = shifts.values()
        if flow_pct:
            assumptions.append(f"Annual owner cash flow {flow_pct:+.1f}%.")
        if cash_adjustment:
            assumptions.append(f"Annual after-tax cash flow adjustment {cash_adjustment:+,.1f} million USD.")
        if growth_pp:
            assumptions.append(f"Long-run growth {growth_pp:+.1f} percentage points.")
        if return_pp:
            assumptions.append(f"Required equity return {return_pp:+.1f} percentage points.")
        if not assumptions:
            continue
        card["assumptions"] = assumptions
        if valuation.get("status") != "available":
            cards.append({**card, "reason": "A comparable annual valuation basis is needed to calculate this impact."})
            continue

        basis = valuation["basis"]
        original_flow = Decimal(basis["cash_flow"])
        changed_flow = original_flow * (1 + flow_pct / PERCENT) + cash_adjustment * MILLION + adjustment
        card["cash_flow_change_millions"] = float((changed_flow - original_flow) / MILLION)
        card["cash_flow_millions"] = float(changed_flow / MILLION)
        config = dict(valuation["assumptions"])
        for key, shift in (("growth_rate", growth_pp), ("required_return", return_pp)):
            config[key] = [float(Decimal(str(rate)) + shift / PERCENT) for rate in config[key]]
        try:
            if changed_flow <= 0:
                raise ValueError
            inputs = _simulation_inputs(config)
        except (KeyError, TypeError, ValueError):
            cards.append({**card, "reason": "The adjusted cash flow or return and growth ranges fall outside the valuation model."})
            continue
        scenario_basis = {**basis, "cash_flow": str(changed_flow)}
        impact = _distribution(_values(scenario_basis, inputs), valuation["price"])
        baseline_median = valuation["current"]["median"]
        card.update({
            "median_value": impact["median"],
            "median_change": round(impact["median"] - baseline_median, 2),
            "share_above_close": impact["probability_above_price"],
        })
        if changed_flow != original_flow and (growth_pp or return_pp):
            cash_only = _distribution(
                _values(scenario_basis, _simulation_inputs(valuation["assumptions"])), valuation["price"],
            )["median"]
            card["median_change_breakdown"] = {
                "cash_flow_first": round(cash_only - baseline_median, 2),
                "return_and_growth_after": round(impact["median"] - cash_only, 2),
            }
        cards.append(card)
    return cards


def _demo_filing_inputs(run_dir: Path, manifest: dict, basis: dict) -> tuple[dict, Decimal]:
    accession = basis["accession"]
    filing = next(doc for doc in manifest["documents"]
                  if doc["label"] == "10-K" and doc["accession_number"] == accession)
    if manifest["filing_selection"]["period"] != basis["end"]:
        raise ValueError("The saved annual filing does not match the scenario basis.")
    source = (run_dir / filing["text_file"]).resolve()
    if source.parent != run_dir.resolve():
        raise ValueError("The saved annual filing must be inside the report folder.")
    lines = source.read_text(encoding="utf-8").splitlines()
    year = basis["end"][:4]
    facts = {}
    for key in (*CASH_FLOW_FIELDS, "service_revenue"):
        line, label = basis["rows"][key]
        before = lines[max(0, line - 60):line - 1]
        if not 1 <= line <= len(lines) or not any(text.startswith(f"{year} | ") for text in before):
            raise ValueError(f"The saved {key} row has no matching annual column.")
        heading, _, row = lines[line - 1].partition("|")
        if heading.strip() != label or not any("(in thousands" in text.lower() for text in before):
            raise ValueError(f"The saved {key} label or units changed.")
        amount = re.match(r"^\s*(?:\$\s*\|\s*)?(\()?\s*(\d[\d,]*)\s*\|", row)
        if not amount:
            raise ValueError(f"The saved {key} amount could not be read.")
        value = int(amount[2].replace(",", "")) * (-1000 if amount[1] else 1000)
        facts[key] = {
            "tag": f"{label} (saved line {line})",
            "unit": "shares" if key == "diluted_shares" else "USD",
            "current": {"val": value, "form": "10-K", "accn": accession, "start": basis["start"], "end": basis["end"]},
        }
    return {"annual_valuation_facts": facts}, Decimal(facts["service_revenue"]["current"]["val"])


def published_scenario_analysis(run_dir: Path, ticker: str, worksheet: dict, manifest: dict) -> dict:
    demo = read_record(run_dir / "scenario_demo.json")
    if not demo:
        return {}
    try:
        facts, service_revenue = _demo_filing_inputs(run_dir, manifest, demo["basis"])
    except (OSError, KeyError, IndexError, StopIteration, TypeError, ValueError):
        return {
            "valuation": {"status": "withheld", "reason": "The saved annual filing inputs could not be matched."},
            "scenarios": [],
        }
    valuation = probabilistic_valuation(ticker, worksheet, facts, spinoff=False, run_dir=run_dir)
    return {
        "valuation": valuation,
        "scenarios": scenario_impacts(valuation, demo["proposals"], service_revenue=service_revenue, saved_demo=True),
    }

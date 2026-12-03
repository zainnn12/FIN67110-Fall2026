import json
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

import one_desk  # Establishes the existing skill import paths.
from factor_check import evaluate, load, V2
from spinoff_tracker import (
    apply_cost, build_decision, compare_trigger, price_hurdle, reviewed_costs, scenario,
)
from worksheet import CONFIG


def test_price_hurdle_keeps_usd_millions():
    assert price_hurdle("270.93", "12.077", CONFIG["low_case"]) == Decimal("490.8032415")
    for price, shares in [("0", "12"), ("270.93", "NaN"), ("Infinity", "5"), ("2", "-1")]:
        with pytest.raises(ValueError):
            price_hurdle(price, shares, CONFIG["low_case"])
    with pytest.raises(ValueError):
        price_hurdle("2", "5", dict(CONFIG["low_case"], haircut="1"))


def test_hurdle_only_when_cash_evidence_is_missing(tmp_path):
    worksheet = {"last_eligible_close_usd": "270.93", "price_date": "2026-11-27",
                 "inputs": {"diluted_shares": {"unit": "shares", "value": "12077000", "accession": "shares"}}}
    decision = build_decision("MSGR", worksheet, {}, tmp_path, [], {})
    assert decision["hurdle_usd_millions"] == "490.8032415"
    assert decision["filed_cash_flow"] is None
    assert decision["standalone_cash_flow"] is None
    assert any("capital expenditures" in item for item in decision["evidence_needed"])
    with pytest.raises(ValueError, match="annual cash-flow basis"):
        scenario(decision, "3")
    worksheet["price_date"] = None
    assert build_decision("MSGR", worksheet, {}, tmp_path, [], {})["hurdle_usd_millions"] is None


def test_replacement_scenario_only_subtracts_increment():
    base = Decimal("100")
    adjusted = apply_cost(base, "2", "5")
    assert adjusted == Decimal("97")
    decision = {"filed_cash_flow": str(base), "standalone_cash_flow": None,
                "diluted_shares_millions": "10", "low_case": CONFIG["low_case"]}
    calculated = scenario(decision, base - adjusted)
    assert calculated["incremental_cost_usd_millions"] == "3"
    assert calculated["scenario_cash_flow_usd_millions"] == "97"
    assert Decimal(calculated["low_value_per_share_usd"]).quantize(Decimal("0.01")) == Decimal("64.67")
    assert decision["filed_cash_flow"] == "100"


def test_unverified_or_conflicting_cost_stays_out(tmp_path):
    source = tmp_path / "separation_sources" / "file.txt"
    source.parent.mkdir()
    source.write_text("Annual after-tax cost is documented.\n", encoding="utf-8")
    decision = {"filed_cash_flow": "100", "basis_accession": "abc", "period": "FY"}
    item = {"arrangement": "IT", "status": "conflicting disclosures",
            "citations": [{"file": "separation_sources/file.txt", "line": 1,
                           "quote": "Annual after-tax cost is documented."}],
            "basis_accession": "abc", "basis_period": "FY", "units": "annual after-tax USD millions",
            "included": "2", "replacement": "5"}
    assert "increment" not in reviewed_costs([item], decision, tmp_path)[0]
    item["status"] = "supported"
    assert reviewed_costs([item], decision, tmp_path)[0]["increment"] == "3"
    item["citations"][0]["quote"] = "Invented"
    assert reviewed_costs([item], decision, tmp_path)[0]["status"] == "source could not be verified"


def test_trigger_requires_new_aligned_annual_filing():
    prev = {"recorded_at": "2026-12-02", "basis_accession": "old", "basis_period_end": "2026-06-30",
            "hurdle_usd_millions": "490.8", "filing_accessions": ["old"]}
    current = {"basis_accession": "new", "basis_period_end": "2027-06-30",
               "basis": "aligned reported-after-spin trailing-twelve-month figures",
               "filed_cash_flow": "500", "filing_accessions": ["new"]}
    assert compare_trigger(current, prev)["status"] == "met"
    assert compare_trigger(dict(current, filed_cash_flow="100"), prev)["status"] == "contradicted"
    assert compare_trigger(dict(current, basis="Form 10 pro forma"), prev)["status"] == "still unresolved"


def test_forward_return_starts_after_inputs_and_uses_same_session_dates():
    plan = dict(load(V2), preregistered_at="2026-12-02T12:00:00-05:00")
    dates = [date(2027, 1, 4) + timedelta(days=i) for i in range(40)]
    dates = [d for d in dates if d.weekday() < 5]
    closes = [{"date": d.isoformat(), "close": "100",
               "closed_at": datetime.combine(d, time(16), ZoneInfo("America/New_York")).isoformat()} for d in dates]
    ready = closes[1]["closed_at"]
    fields = ("relative_company_size_ratio", "price_decline_percent", "distinct_qualifying_insiders")
    observation = {"ticker": "TEST", "distribution_date": "2026-12-04",
                   "factor_inputs": dict(zip(fields, ["0.05", "15", 2])),
                   "available_at": {field: ready for field in fields},
                   "day20_closed_at": closes[0]["closed_at"], "frozen_at": ready,
                   "regular_closes": {closes[2]["date"]: "10", closes[22]["date"]: "11"}}
    result = evaluate(plan, [observation], closes)
    row = result["comparisons"][0]
    assert (row["entry_date"], row["exit_date"]) == (closes[2]["date"], closes[22]["date"])
    assert result["sample_size"] == 1
    assert result["hit_rate"] == result["base_rate"] == "1"
    pending = evaluate(plan, [observation], closes[:22])
    assert pending["pending_count"] == 1 and pending["hit_rate"] is None
    assert evaluate(plan, [], closes)["status"] == "empty prospective sample"
    late = evaluate(plan, [dict(observation, frozen_at=closes[2]["closed_at"])], closes)
    assert late["ineligible_count"] == 1 and late["sample_size"] == 0


def test_saved_screen_next_checks_and_replay(tmp_path):
    final = one_desk.run_desk("SCREEN", run_root=tmp_path, saved_screen=True)
    assert one_desk.replay(final.parent)
    screen = json.loads((final.parent / "screen_next_checks.json").read_text())
    msgr = next(row for row in screen if row["ticker"] == "MSGR")
    assert not msgr["rankable"]
    assert any("20-trading-day close" in pair[1] for pair in msgr["checks"])
    assert any("parent’s comparable asset figure" in pair[1] for pair in msgr["checks"])


def test_msgr_audit_verifies_saved_issuer_and_parent_lines(tmp_path):
    from spinoff_tracker import audit_arrangements

    registry = one_desk.DEFAULT_REGISTRY
    record = one_desk.registry_row("MSGR", registry)
    form, _ = one_desk.saved_form10_evidence("MSGR", record)
    audit, sources = audit_arrangements(record, form, tmp_path, registry, one_desk.ROOT)
    by_name = {row["arrangement"]: row for row in audit}
    assert by_name["Group ticket sales"]["status"] == "supported"
    assert by_name["Transition services replacement cost"]["status"] == "term undisclosed"
    assert by_name["Parent confirmation of transition services"]["status"] == "supported"
    assert by_name["Distribution completion"]["citations"][0]["accession"] == "0001193125-26-434274"
    assert "EX-10.1" in sources
    for row in audit:
        for quote in row["citations"]:
            text = (tmp_path / quote["file"]).read_text(encoding="utf-8")
            assert text.splitlines()[quote["line"] - 1] == quote["quote"]

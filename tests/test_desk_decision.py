import json

from crsp_spinoff_base_rate import calculate_base_rate
from desk_decision import probabilistic_valuation, recommendation_check, without_advisor_report


ACCESSION = "0000027419-26-000053"


def write_json(path, payload):
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_recommendation_gate_checks_source_lines_and_periods(tmp_path):
    write_json(tmp_path / "manifest.json", {"documents": [
        {"label": "10-Q", "accession_number": ACCESSION, "text_file": "quarter.txt"},
    ]})
    write_json(tmp_path / "quarterly_release_evidence.json", {
        "resolved": {"period_ends": ["2026-10-31", "2025-11-01"]},
    })
    filing = (
        "Summary | Three Months Ended | Nine Months Ended\n"
        "(dollars in millions) | October 31, 2026 | November 1, 2025 | October 31, 2026 | November 1, 2025\n"
        "Operating income | 1,672 | 948 | 5,367 | 3,737\n"
        "Summary | Nine Months Ended\n"
        "(dollars in millions) | October 31, 2026 | November 1, 2025\n"
        "Operating income | 5,367 | 3,737\n"
    )
    (tmp_path / "quarter.txt").write_text(filing)

    def draft(line):
        return (
            "## Overview\nEvidence remains visible.\n\n## Investment Recommendation\n"
            f"**Recommendation:** Hold\n**Deciding number:** 76.4 (Operating-income growth YoY, L{line}, accession {ACCESSION})\n"
        )

    assert recommendation_check(tmp_path, draft(1))["status"] == "withheld"
    assert recommendation_check(tmp_path, draft(6))["status"] == "withheld"
    assert recommendation_check(tmp_path, draft(6))["possible_source"]["line"] == 3
    approved = recommendation_check(tmp_path, draft(3))
    assert approved["status"] == "deciding number supported"
    assert approved["recommendation"] == "Hold"
    assert "Hold" not in without_advisor_report(draft(6))
    assert "Overview" in without_advisor_report(draft(6))


def annual_facts(income=600, fiscal_year=2026):
    accession = f"0000320193-{fiscal_year % 100:02}-000026"
    measures = {
        "net_income": (income, "USD"), "depreciation_and_amortization": (75, "USD"),
        "property_additions": (50, "USD"), "diluted_shares": (100, "shares"),
    }
    return {"facts": {
        key: {"tag": key, "unit": unit, "current": {
            "val": value, "form": "10-K", "accn": accession,
            "start": f"{fiscal_year - 1}-10-01", "end": f"{fiscal_year}-09-30",
        }}
        for key, (value, unit) in measures.items()
    }}


def test_valuation_holds_price_and_draws_constant_for_comparable_filings(tmp_path):
    old = tmp_path / "DESK_2025-12-05_18-27-37-661471"
    current = tmp_path / "DESK_2026-12-05_18-27-37-661471"
    old.mkdir()
    basis = {"last_eligible_close_usd": "60.00", "price_date": "2025-12-05"}
    prior = probabilistic_valuation("AAPL", basis, annual_facts(500, 2025), spinoff=False, run_dir=old)
    write_json(old / "decision_analysis.json", {"valuation": prior})
    write_json(old / "run_manifest.json", {"ticker": "AAPL"})
    updated_price = {"last_eligible_close_usd": "75.00", "price_date": "2026-12-05"}
    result = probabilistic_valuation("AAPL", updated_price, annual_facts(), spinoff=False, run_dir=current)
    repeat = probabilistic_valuation("AAPL", updated_price, annual_facts(), spinoff=False, run_dir=current)
    assert result == repeat
    assert result["status"] == "available"
    assert result["price"] == 75
    assert result["previous"]["basis"]["end"] == "2025-09-30"
    for distribution in (result["current"], result["previous"]):
        assert len(distribution["values"]) == result["assumptions"]["draws"]
        assert distribution["above_price"] == sum(value > 75 for value in distribution["values"])
    assert result["current"]["probability_above_price"] > result["previous"]["probability_above_price"]


def test_valuation_withholds_negative_or_mismatched_annual_cash_flow(tmp_path):
    price = {"last_eligible_close_usd": "60.00", "price_date": "2026-12-05"}
    assert "positive annual" in probabilistic_valuation(
        "AAPL", price, annual_facts(-50), spinoff=False, run_dir=tmp_path,
    )["reason"]
    inconsistent = annual_facts()
    inconsistent["facts"]["diluted_shares"]["current"]["end"] = "2026-06-30"
    assert "do not share" in probabilistic_valuation(
        "AAPL", price, inconsistent, spinoff=False, run_dir=tmp_path,
    )["reason"]


def test_crsp_counts_mature_windows_and_retains_delisted_companies(tmp_path):
    stocks, market = tmp_path / "stocks.csv", tmp_path / "market.csv"
    stocks.write_text(
        "permno,date,total_return\n"
        "101,2024-01-02,0\n101,2024-06-03,.20\n101,2025-01-02,.01\n"
        "102,2024-01-02,0\n102,2024-06-03,-1\n"
    )
    market.write_text(
        "date,total_return\n2024-01-02,0\n2024-06-03,.05\n"
        "2025-01-02,.05\n2025-05-01,0\n"
    )
    events = [
        {"permno": 101, "ticker": "ONE", "accession": ACCESSION,
         "distribution_date": "2024-01-01", "first_regular_close": "2024-01-02"},
        {"permno": 102, "ticker": "TWO", "accession": ACCESSION,
         "distribution_date": "2024-01-01", "first_regular_close": "2024-01-02",
         "delisted_on": "2024-06-03", "delisting_return_included": True},
        {"permno": 103, "ticker": "THREE", "accession": ACCESSION,
         "distribution_date": "2025-04-30", "first_regular_close": "2025-05-01"},
    ]
    cohort = {"through_date": "2025-05-01", "benchmark": "VWRETD", "events": events}
    result = calculate_base_rate(cohort, stocks, market)
    assert (result["completed"], result["beaten"], result["rate"], result["pending"]) == (2, 1, .5, 1)
    assert result["outcomes"][1]["total_return"] == "-1"
    events[1]["delisting_return_included"] = False
    assert calculate_base_rate(cohort, stocks, market)["missing"] == 1

import json

from crsp_spinoff_base_rate import calculate_base_rate
from desk_decision import (probabilistic_valuation, quarterly_deciding_evidence,
                           recommendation_check, without_advisor_report)
from equity_research_data import Filing, apply_primary_filing_scope, extract_annual_valuation_facts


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


def test_advisor_uses_checked_consolidated_release_row_when_draft_loses_citation(tmp_path):
    (tmp_path / "nodes").mkdir()
    advisor = tmp_path / "nodes" / "04_investment_advisor_output.json"
    write_json(tmp_path / "manifest.json", {"documents": [
        {"label": "8-K", "accession_number": ACCESSION, "text_file": "index.txt"},
        {"label": "8-K_EX-99.1", "accession_number": ACCESSION, "text_file": "release.txt"},
    ]})
    write_json(tmp_path / "quarterly_release_evidence.json", {
        "release_accession": ACCESSION, "resolved": {"period_ends": ["2026-10-03", "2025-09-27"]},
    })
    (tmp_path / "release.txt").write_text(
        "Segment information\n"
        "Three Months Ended | Nine Months Ended\n"
        "(in millions) | October 3, 2026 | September 27, 2025 | October 3, 2026 | September 27, 2025\n"
        "Operating income | 10 | 2 | 15 | 12\n"
        "Condensed consolidated statements of earnings\n"
        "Three Months Ended | Nine Months Ended\n"
        "(in millions) | October 3, 2026 | September 27, 2025 | October 3, 2026 | September 27, 2025\n"
        "Income from operations | 31.4 | 21.6 | 73.5 | 63.5\n"
    )
    report = "## Investment Recommendation\nThe draft's prose lost the evidence line."
    assert quarterly_deciding_evidence(tmp_path)["line"] == 8
    source = f"Operating income $31.4M vs $21.6M, exhibit accession {ACCESSION}, lines 66–67"
    write_json(advisor, {"recommendation": "Hold", "deciding_number": "45.4%", "deciding_number_source": source})
    checked = recommendation_check(tmp_path, report)
    assert checked["recommendation"] == "Hold"
    assert checked["line_start"] == checked["line_end"] == 8
    for number, citation in (("45.5%", source), ("45.4%", "Non-GAAP " + source),
                             ("45.4%", source.replace("31.4", "73.5"))):
        write_json(advisor, {"recommendation": "Hold", "deciding_number": number, "deciding_number_source": citation})
        refused = recommendation_check(tmp_path, report)
        assert refused["status"] == "withheld"
        assert refused["quarterly_deciding_evidence"]["line"] == 8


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


def test_valuation_uses_a_separate_annual_basis_when_report_uses_a_quarter(tmp_path):
    filing = Filing("0001628280-25-056742", "10-K", "2025-12-12", "2025-10-26", "amat.htm", "", "")
    fact = {"start": "2024-10-28", "end": filing.report_date,
            "form": filing.form, "accn": filing.accession_number, "fp": "FY"}
    concepts = {
        tag: {"units": {unit: [{**fact, "val": value}]}}
        for tag, unit, value in (
            ("NetIncomeLoss", "USD", 6998),
            ("DepreciationAndAmortization", "USD", 435),
            ("PaymentsToAcquirePropertyPlantAndEquipment", "USD", 1420),
            ("WeightedAverageNumberOfDilutedSharesOutstanding", "shares", 803),
        )
    }
    concepts["DepreciationDepletionAndAmortization"] = {"units": {"USD": [
        {**fact, "accn": "0001628280-26-000001", "val": 999}
    ]}}
    scoped = apply_primary_filing_scope(annual_facts(), "10-Q")
    assert scoped["facts"]["net_income"]["current"] is None
    scoped["annual_valuation_facts"] = extract_annual_valuation_facts(
        {"facts": {"us-gaap": concepts}}, filing
    )
    price = {"last_eligible_close_usd": "321.60", "price_date": "2026-12-04"}
    available = probabilistic_valuation("AMAT", price, scoped, spinoff=False, run_dir=tmp_path)
    assert available["status"] == "available"
    assert available["basis"]["accession"] == filing.accession_number
    assert available["basis"]["cash_flow"] == "6013"
    assert available["basis"]["inputs"]["depreciation_and_amortization"]["tag"] == "DepreciationAndAmortization"

    del concepts["DepreciationAndAmortization"]
    scoped["annual_valuation_facts"] = extract_annual_valuation_facts(
        {"facts": {"us-gaap": concepts}}, filing
    )
    withheld = probabilistic_valuation("AMAT", price, scoped, spinoff=False, run_dir=tmp_path)
    assert withheld["status"] == "withheld"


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


def test_net_income_can_support_a_decision_when_operating_income_is_absent(tmp_path):
    (tmp_path / "nodes").mkdir()
    write_json(tmp_path / "manifest.json", {"documents": [
        {"label": "8-K_EX-99.1", "accession_number": ACCESSION, "text_file": "release.txt"},
    ]})
    write_json(tmp_path / "quarterly_release_evidence.json", {
        "release_accession": ACCESSION, "resolved": {"period_ends": ["2026-09-26", "2025-09-27"]},
    })
    (tmp_path / "release.txt").write_text(
        "Consolidated Statements of Operations (Unaudited)\n"
        "Three Months Ended | Nine Months Ended\n"
        "(in millions) | September 26, 2026 | September 27, 2025 | September 26, 2026 | September 27, 2025\n"
        "Net income | 737 | 654 | 1,635 | 2,292\n"
        "Net income attributable to noncontrolling interests | 11 | 10 | 29 | 27\n"
        "Net income attributable to Aerospace | 726 | 644 | 1,606 | 2,265\n"
    )
    evidence = quarterly_deciding_evidence(tmp_path)
    assert (evidence["measure"], evidence["current"], evidence["prior"]) == ("attributable_net_income", "726", "644")
    advisor = tmp_path / "nodes" / "04_investment_advisor_output.json"
    write_json(advisor, {"recommendation": "Hold", "deciding_number": "12.7%",
                        "deciding_number_source": f"GAAP net income attributable to Aerospace, 726 versus 644 USD millions, accession {ACCESSION}, line 6"})
    assert recommendation_check(tmp_path, "")["recommendation"] == "Hold"
    write_json(advisor, {"recommendation": "Hold", "deciding_number": "12.7%",
                        "deciding_number_source": f"GAAP operating income, 726 versus 644 USD millions, accession {ACCESSION}, line 6"})
    assert recommendation_check(tmp_path, "")["status"] == "withheld"

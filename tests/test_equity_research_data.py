from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal

from equity_research_data import (
    DILUTED_EPS_LINE_RE,
    REVENUE_LINE_RE,
    Company,
    DownloadedResource,
    Filing,
    DeskError,
    SecClient,
    calculate_metrics,
    apply_primary_filing_scope,
    extract_aligned_facts,
    find_earnings_release_exhibit,
    find_exhibit_991_url,
    format_quarterly_release_metrics,
    matching_release_lines,
    parse_quarterly_release_metrics,
    reconcile_quarterly_release_metrics,
    select_required_filings,
)


def _periodic_filing(form: str, filing_date: str, accession: str) -> Filing:
    return Filing(
        accession_number=accession,
        form=form,
        filing_date=filing_date,
        report_date="2026-09-30",
        primary_document=f"{form.replace('-', '').lower()}.htm",
        items="2.02" if form == "8-K" else "",
        acceptance_datetime=f"{filing_date}T18:00:00",
    )


class _Item202Client:
    def fetch(self, url: str) -> DownloadedResource:
        return DownloadedResource(
            url=url,
            content=b"<html><body>Item 2.02 Results of Operations</body></html>",
            content_type="text/html",
            encoding="utf-8",
        )


def test_primary_filing_selection_keeps_standard_10k_form():
    k = _periodic_filing("10-K", "2026-11-02", "annual-accession")
    q = _periodic_filing("10-Q", "2026-11-03", "quarter-accession")
    eight_k = _periodic_filing("8-K", "2026-11-04", "release-accession")
    selected = select_required_filings(
        _Item202Client(), Company("TST", 1, "Test Co"), [k, q, eight_k],
        spinoff_date="2026-10-26",
    )
    assert selected["primary_form"] == "10-K"
    assert selected["primary"].accession_number == "annual-accession"
    assert selected["primary"].report_date == "2026-09-30"
    assert "First available primary 10-K" in selected["selection_reason"]


def test_primary_filing_selection_uses_10q_when_no_10k_exists():
    q = _periodic_filing("10-Q", "2026-11-02", "quarter-accession")
    eight_k = _periodic_filing("8-K", "2026-11-03", "release-accession")
    selected = select_required_filings(
        _Item202Client(), Company("TST", 1, "Test Co"), [q, eight_k],
        spinoff_date="2026-10-26",
    )
    assert selected["primary_form"] == "10-Q"
    assert selected["primary"].accession_number == "quarter-accession"
    assert selected["primary"].report_date == "2026-09-30"
    assert "after the 2026-10-26 distribution date" in selected["selection_reason"]


def test_registration_statement_is_not_selected_as_primary_periodic_filing():
    registration = _periodic_filing("10-12B/A", "2026-10-01", "registration-accession")
    eight_k = _periodic_filing("8-K", "2026-11-03", "release-accession")
    with unittest.TestCase().assertRaisesRegex(DeskError, "No primary 10-Q or 10-K"):
        select_required_filings(
            _Item202Client(), Company("TST", 1, "Test Co"), [registration, eight_k],
            spinoff_date="2026-10-26",
        )


def test_annual_only_metrics_are_not_established_for_10q_fallback():
    facts = {"facts": {"revenue": {"current": {"val": 123}, "prior": {"val": 100}}}}
    result = apply_primary_filing_scope(facts, "10-Q")
    assert result["facts"]["revenue"] == {"current": None, "prior": None}
    assert result["annual_only_metrics_status"].startswith("not established")


def test_10q_fallback_can_continue_without_annual_revenue_facts():
    result = extract_aligned_facts(
        Company("TST", 1, "Test Co"), {"facts": {"us-gaap": {}}},
        allow_missing_annual=True,
    )
    result = apply_primary_filing_scope(result, "10-Q")
    assert result["fiscal_year_period_end"] == "not established"
    assert result["facts"]["revenue"]["current"] is None
    assert result["annual_only_metrics_status"].startswith("not established")


def test_quarter_headers_select_prior_year_instead_of_intervening_quarter():
    release = """
    Condensed Consolidated Statements of Operations
    (in thousands, except per share amounts)
    Three Months Ended | Nine Months Ended
    September 30, 2026 | June 30, 2026 | September 30, 2025 | September 30, 2026 | September 30, 2025
    Revenues | $ | 12,874,176 | $ | 12,559,938 | $ | 11,510,307 | $ | 37,683,871 | $ | 33,132,274
    Earnings per share:
    Diluted | $ | 0.87 | $ | 0.80 | $ | 0.59 | $ | 2.90 | $ | 1.97
    """
    metrics = parse_quarterly_release_metrics(release)
    assert metrics.period_ends == (date(2026, 9, 30), date(2025, 9, 30))
    assert metrics.revenue.prior == Decimal("11510307")
    assert metrics.gaap_diluted_eps.prior == Decimal("0.59")


def test_quarter_headers_follow_period_groups_and_reverse_ordered_dates():
    release = """
    Consolidated Statements of Income
    (in millions)
    Nine Months Ended | Three Months Ended
    9/30/2025 | 9/30/2026 | 9/30/2025 | 9/30/2026
    Net Revenue | 400 | 500 | 140 | 170
    GAAP diluted EPS | $ 3.80 | $ 4.70 | $ 1.20 | $ 1.45
    """
    metrics = parse_quarterly_release_metrics(release)
    assert (metrics.revenue.current, metrics.revenue.prior) == (Decimal(170), Decimal(140))
    assert metrics.gaap_diluted_eps.current == Decimal("1.45")


def test_statement_header_combines_shared_month_and_day_with_year_columns():
    release = """
    Consolidated Statements of Earnings
    (in millions) | Third Quarter Ended September 30 | Nine Months Ended September 30
    2026 | 2025 | 2026 | 2025
    Net revenues | 17,404 | 15,776 | 49,396 | 44,542
    Diluted earnings per share | $ 2.37 | $ 0.10 | $ 4.79 | $ 1.34
    """
    metrics = parse_quarterly_release_metrics(release)
    assert metrics.period_ends == (date(2026, 9, 30), date(2025, 9, 30))
    assert metrics.revenue.current == Decimal(17404)
    assert metrics.gaap_diluted_eps.prior == Decimal("0.10")


def test_quarterly_revenue_excludes_a_guidance_midpoint_and_range():
    guidance = """
    First quarter business outlook
    (In millions)
    Total revenue | $ | 11,100 | +/- | $ | 500
    """
    actuals = """
    Unaudited Consolidated Condensed Statements of Operations
    Three Months Ended | Twelve Months Ended
    (In millions, except per share amounts) | October 25, 2026 | October 26, 2025 | October 25, 2026 | October 26, 2025
    Revenue | $ | 10,409 | $ | 6,800 | $ | 34,446 | $ | 28,368
    GAAP diluted EPS | 3.40 | 2.38 | 12.62 | 8.66
    """
    assert parse_quarterly_release_metrics(guidance, allow_partial=True).revenue is None
    metrics = parse_quarterly_release_metrics(guidance + actuals)
    assert metrics.period_ends == (date(2026, 10, 25), date(2025, 10, 26))
    assert (metrics.revenue.current, metrics.revenue.prior) == (Decimal(10409), Decimal(6800))


def test_missing_quarter_cell_does_not_shift_later_period_values():
    release = """
    Consolidated Statements of Income
    Three Months Ended | Nine Months Ended
    2026-09-30 | 2025-09-30 | 2026-09-30 | 2025-09-30
    Net Revenue | 170 | 140 | 500 | 400
    GAAP diluted EPS | — | $ 1.20 | $ 4.70 | $ 3.80
    """
    metrics = parse_quarterly_release_metrics(release, allow_partial=True)
    assert metrics.revenue.current == Decimal(170)
    assert metrics.gaap_diluted_eps is None


def test_aligned_sec_facts_confirm_release_revenue_and_supply_missing_eps():
    release = parse_quarterly_release_metrics("""
    Consolidated Statements of Income
    (in millions)
    Quarter Ended
    September 30, 2026 | September 30, 2025
    Revenue | 25 | 24
    Core diluted EPS | 9.99 | 8.88
    """, allow_partial=True)
    filing = _periodic_filing("10-Q", "2026-10-14", "0000000001-26-000003")

    def points(first, second):
        return [
            {"start": f"{year}-07-01", "end": f"{year}-09-30", "form": "10-Q",
             "accn": filing.accession_number, "val": value}
            for year, value in ((2026, first), (2025, second))
        ]

    eps_points = points(2.23, 1.90)
    taxonomy = {
        "Revenues": {"units": {"USD": points(25_274_000, 23_937_000)}},
        "EarningsPerShareDiluted": {"units": {"USD/shares": [
            *eps_points,
            {**eps_points[0], "start": "2026-01-01", "val": 6.1},
            {**eps_points[0], "accn": "0000000001-26-000004", "val": 7.7},
        ]}},
    }
    facts = {"facts": {"us-gaap": taxonomy}}
    metrics = reconcile_quarterly_release_metrics(release, facts, filing)

    assert metrics.revenue.current == Decimal(25)
    assert metrics.checks["revenue"].startswith("earnings release agrees")
    assert metrics.gaap_diluted_eps.current == Decimal("2.23")
    assert metrics.gaap_diluted_eps.prior == Decimal("1.9")
    assert metrics.filing_facts["gaap_diluted_eps"]["current"]["accn"] == filing.accession_number
    output = format_quarterly_release_metrics(metrics, "0000000001-26-000002")
    assert any(
        "10-Q accession 0000000001-26-000003" in line and "EarningsPerShareDiluted" in line
        for line in output
    )

    wrong_filing = _periodic_filing("10-Q", "2026-11-15", "0000000001-26-000004")
    assert reconcile_quarterly_release_metrics(release, facts, wrong_filing).gaap_diluted_eps is None

    taxonomy["Revenues"]["units"]["USD"][0]["val"] = 30_000_000
    conflict = reconcile_quarterly_release_metrics(release, facts, filing)
    assert conflict.revenue is None
    assert conflict.gaap_diluted_eps.current == Decimal("2.23")
    assert "disagree" in conflict.checks["revenue"]
    assert "Revenue growth arithmetic: N/A (quarterly revenue pair unavailable)" in format_quarterly_release_metrics(conflict, "release")


def test_sec_disk_cache_avoids_duplicate_filing_fetch(tmp_path):
    class Response:
        content=b"sec evidence"
        headers={"Content-Type":"text/plain"}
        encoding="utf-8"
        status_code=200
        def raise_for_status(self): pass
    class Session:
        def __init__(self): self.calls=0
        def mount(self,*args): pass
        def get(self,*args,**kwargs): self.calls+=1; return Response()
    first=SecClient("test-agent",min_interval=0,cache_dir=tmp_path/"cache")
    first.session=Session()
    url="https://www.sec.gov/Archives/edgar/data/1/000000000126000001/doc.htm"
    assert first.fetch(url).content==b"sec evidence"
    assert first.session.calls==1
    second=SecClient("test-agent",min_interval=0,cache_dir=tmp_path/"cache")
    second.session=Session()
    assert second.fetch(url).content==b"sec evidence"
    assert second.session.calls==0


def duration_point(
    value: float,
    start: str,
    end: str,
    accession: str,
    filed: str,
) -> dict[str, object]:
    return {
        "start": start,
        "end": end,
        "val": value,
        "accn": accession,
        "fy": int(end[:4]),
        "fp": "FY",
        "form": "10-K",
        "filed": filed,
    }


def instant_point(
    value: float,
    end: str,
    accession: str,
    filed: str,
) -> dict[str, object]:
    return {
        "end": end,
        "val": value,
        "accn": accession,
        "fy": int(end[:4]),
        "fp": "FY",
        "form": "10-K",
        "filed": filed,
    }


class FactSelectionTests(unittest.TestCase):
    def setUp(self) -> None:
        current_start = "2024-01-01"
        current_end = "2024-12-31"
        prior_start = "2023-01-01"
        prior_end = "2023-12-31"
        current_accession = "0000000000-25-000001"
        prior_accession = "0000000000-24-000001"

        def duration_units(current: float, prior: float) -> dict[str, object]:
            return {
                "USD": [
                    duration_point(
                        prior,
                        prior_start,
                        prior_end,
                        prior_accession,
                        "2024-02-01",
                    ),
                    duration_point(
                        current,
                        current_start,
                        current_end,
                        current_accession,
                        "2025-02-01",
                    ),
                ]
            }

        def instant_units(current: float, prior: float) -> dict[str, object]:
            return {
                "USD": [
                    instant_point(prior, prior_end, prior_accession, "2024-02-01"),
                    instant_point(current, current_end, current_accession, "2025-02-01"),
                ]
            }

        self.company_facts = {
            "facts": {
                "us-gaap": {
                    "Revenues": {
                        "label": "Revenue",
                        "units": {
                            "USD": [
                                duration_point(
                                    80,
                                    "2022-01-01",
                                    "2022-12-31",
                                    "0000000000-23-000001",
                                    "2023-02-01",
                                )
                            ]
                        },
                    },
                    "RevenueFromContractWithCustomerExcludingAssessedTax": {
                        "label": "Revenue",
                        "units": duration_units(120, 100),
                    },
                    "OperatingIncomeLoss": {
                        "label": "Operating income",
                        "units": duration_units(24, 15),
                    },
                    "NetIncomeLoss": {
                        "label": "Net income",
                        "units": duration_units(18, 12),
                    },
                    "EarningsPerShareDiluted": {
                        "label": "Diluted EPS",
                        "units": {
                            "USD/shares": [
                                duration_point(
                                    2.0,
                                    prior_start,
                                    prior_end,
                                    prior_accession,
                                    "2024-02-01",
                                ),
                                duration_point(
                                    3.0,
                                    current_start,
                                    current_end,
                                    current_accession,
                                    "2025-02-01",
                                ),
                            ]
                        },
                    },
                    "StockholdersEquity": {
                        "label": "Equity",
                        "units": instant_units(90, 70),
                    },
                    "LongTermDebtNoncurrent": {
                        "label": "Long-term debt",
                        "units": instant_units(30, 32),
                    },
                    "LongTermDebtCurrent": {
                        "label": "Current debt",
                        "units": instant_units(6, 5),
                    },
                    "NetCashProvidedByUsedInOperatingActivities": {
                        "label": "Cash from operations",
                        "units": duration_units(28, 20),
                    },
                    "PaymentsToAcquirePropertyPlantAndEquipment": {
                        "label": "Property additions",
                        "units": duration_units(8, 7),
                    },
                }
            }
        }

    def test_selects_newest_candidate_and_aligns_periods(self) -> None:
        fact_set = extract_aligned_facts(
            Company(ticker="TEST", cik=1, name="Issuer"),
            self.company_facts,
        )
        revenue = fact_set["facts"]["revenue"]
        self.assertEqual(
            revenue["tag"],
            "RevenueFromContractWithCustomerExcludingAssessedTax",
        )
        self.assertEqual(fact_set["fiscal_year_period_end"], "2024-12-31")
        self.assertEqual(fact_set["prior_year_period_end"], "2023-12-31")
        self.assertEqual(revenue["current"]["val"], 120)
        self.assertEqual(revenue["prior"]["val"], 100)

    def test_revenue_candidate_order_breaks_same_period_tie(self) -> None:
        revenue_facts = self.company_facts["facts"]["us-gaap"]
        revenue_facts["Revenues"] = {
            "label": "Total revenues",
            "units": {
                "USD": [
                    duration_point(
                        110,
                        "2023-01-01",
                        "2023-12-31",
                        "0000000000-24-000001",
                        "2024-02-01",
                    ),
                    duration_point(
                        130,
                        "2024-01-01",
                        "2024-12-31",
                        "0000000000-25-000001",
                        "2025-02-01",
                    ),
                ]
            },
        }
        revenue_facts["RevenueFromContractWithCustomerExcludingAssessedTax"][
            "label"
        ] = "Net sales"

        fact_set = extract_aligned_facts(
            Company(ticker="TEST", cik=1, name="Issuer"),
            self.company_facts,
        )
        revenue = fact_set["facts"]["revenue"]

        self.assertEqual(revenue["tag"], "Revenues")
        self.assertEqual(revenue["current"]["val"], 130)
        self.assertEqual(revenue["prior"]["val"], 110)

    def test_calculator_prints_the_required_arithmetic(self) -> None:
        fact_set = extract_aligned_facts(
            Company(ticker="TEST", cik=1, name="Issuer"),
            self.company_facts,
        )
        results = dict(calculate_metrics(fact_set, Decimal(30)))
        self.assertIn("(120 - 100) / 100 = 20.00%", results["Revenue growth"])
        self.assertIn("24 / 120 = 20.00%", results["Operating margin"])
        self.assertIn("18 / ((90 + 70) / 2) = 22.50%", results["Return on average equity"])
        self.assertIn("(30 + 6) / 90 = 0.4x", results["Debt to equity"])
        self.assertIn("28 - 8 = 20", results["Free cash flow"])
        self.assertIn("30 / 3 = 10x", results["P/E"])


class FilingAndReleaseParsingTests(unittest.TestCase):
    def test_finds_exhibit_99_named_in_item_202(self) -> None:
        index = "https://www.sec.gov/Archives/edgar/data/27419/000002741926000051/index.htm"
        html = """
        <table>
          <tr><td>2</td><td>EX-99</td>
              <td><a href="a2026q3ex-99.htm">a2026q3ex-99.htm</a></td><td>EX-99</td></tr>
          <tr><td>3</td><td>Supplement</td>
              <td><a href="supplement.htm">supplement.htm</a></td><td>EX-99.1</td></tr>
        </table>
        """
        primary = "Item 2.02\nThe News Release is attached hereto as Exhibit 99.\nItem 9.01\nExhibit 99.1: Supplement."
        exhibit = find_earnings_release_exhibit(index, html, primary)
        self.assertEqual(exhibit.number, "99")
        self.assertEqual(exhibit.url, index.replace("index.htm", "a2026q3ex-99.htm"))

    def test_does_not_treat_unconfirmed_exhibit_99_as_the_release(self) -> None:
        html = "<tr><td>2</td><td>EX-99</td><td><a href='other.htm'>Document</a></td><td>EX-99</td></tr>"
        primary = "Item 2.02\nRelease details.\nItem 9.01\nExhibit 99: Other material."
        with self.assertRaisesRegex(DeskError, "Earnings Exhibit 99.1 was not found"):
            find_earnings_release_exhibit("https://www.sec.gov/example-index.htm", html, primary)

    def test_finds_exhibit_991(self) -> None:
        html = """
        <table class="tableFile">
          <tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th></tr>
          <tr><td>2</td><td>Earnings release</td>
              <td><a href="release.htm">release.htm</a></td><td>EX-99.1</td></tr>
        </table>
        """
        url = find_exhibit_991_url(
            "https://www.sec.gov/Archives/edgar/data/1/2/index.html",
            html,
        )
        self.assertEqual(
            url,
            "https://www.sec.gov/Archives/edgar/data/1/2/release.htm",
        )

    def test_finds_revenue_and_diluted_eps_lines(self) -> None:
        text = """
        Total revenue | $ | 120 | $ | 100
        Deferred revenue | $ | 10 | $ | 8
        Revenue growth across products at WWDC26
        Proceeds from sales of marketable securities | 12 | 10
        Operating expenses | $ | 50 | $ | 45
        Diluted earnings per share | $ | 3.00 | $ | 2.00
        """
        self.assertEqual(
            matching_release_lines(text, REVENUE_LINE_RE),
            ["Total revenue | $ | 120 | $ | 100"],
        )
        self.assertEqual(
            matching_release_lines(text, DILUTED_EPS_LINE_RE),
            ["Diluted earnings per share | $ | 3.00 | $ | 2.00"],
        )

    def test_parses_comparative_gaap_rows_and_excludes_adjusted_eps(self) -> None:
        text = """
        Example Group Consolidated Statements of Income (Unaudited)
        Three Months Ended
        (Amounts in millions, except per share data)
        Total revenues | $ | 1,250 | $ | 1,000 | 25.0 | %
        Diluted net income per common share attributable to Example Group | $ | 1.23 | $ | 0.98 | 25.5 | %
        Adjusted diluted earnings per share | $ | 1.45 | $ | 1.10
        """
        metrics = parse_quarterly_release_metrics(text)

        self.assertEqual(metrics.revenue.current, Decimal("1250"))
        self.assertEqual(metrics.revenue.prior, Decimal("1000"))
        self.assertEqual(metrics.revenue.unit, "million")
        self.assertEqual(metrics.gaap_diluted_eps.current, Decimal("1.23"))
        self.assertEqual(metrics.gaap_diluted_eps.prior, Decimal("0.98"))
        self.assertNotIn(
            "Adjusted",
            metrics.gaap_diluted_eps.source_line,
        )

    def test_prefers_consolidated_service_revenue_and_vehicle_sales_total(self) -> None:
        text = """
        Consolidated Statements of Income
        (In thousands, except per share amounts)
        Three Months Ended October 31,
        2026 | 2025 | % Change
        Service revenues | $ | 1,020,882 | $ | 991,845 | 2.9 | %
        Vehicle sales | 190,062 | 163,185 | 16.5 | %
        Total service revenues and vehicle sales | 1,210,944 | 1,155,030 | 4.8 | %
        Diluted net income per common share | $ | 0.35 | $ | 0.41
        Non-GAAP diluted net income per common share | $ | 0.37 | $ | 0.41
        """

        metrics = parse_quarterly_release_metrics(text)

        self.assertEqual(metrics.revenue.current, Decimal("1210944"))
        self.assertEqual(metrics.revenue.prior, Decimal("1155030"))
        self.assertEqual(metrics.revenue.unit, "thousand")
        self.assertEqual(metrics.gaap_diluted_eps.current, Decimal("0.35"))
        self.assertEqual(metrics.gaap_diluted_eps.prior, Decimal("0.41"))

    def test_parses_net_operating_revenues_for_the_quarter(self) -> None:
        text = """
        Consolidated Statements of Income
        (In millions except per share data)
        Three Months Ended
        October 2, 2026 | September 26, 2025 | % Change
        Net Operating Revenues | $ | 13,380 | $ | 12,455 | 7
        Diluted Net Income Per Share 1 | $ | 0.93 | $ | 0.86 | 8
        Consolidated Statements of Income
        (In millions except per share data)
        Nine Months Ended
        October 2, 2026 | September 26, 2025 | % Change
        Net Operating Revenues | $ | 39,232 | $ | 36,119 | 9
        Diluted Net Income Per Share 1 | $ | 2.86 | $ | 2.51 | 14
        """

        metrics = parse_quarterly_release_metrics(text)

        self.assertEqual(metrics.revenue.current, Decimal("13380"))
        self.assertEqual(metrics.revenue.prior, Decimal("12455"))
        self.assertEqual(metrics.revenue.unit, "million")
        self.assertEqual(metrics.gaap_diluted_eps.current, Decimal("0.93"))
        self.assertEqual(metrics.gaap_diluted_eps.prior, Decimal("0.86"))
        later_period = text[text.index("Nine Months Ended"):]
        with self.assertRaisesRegex(DeskError, "current and prior quarterly revenue"):
            parse_quarterly_release_metrics(later_period)

    def test_parses_diluted_at_end_and_parenthesized_loss(self) -> None:
        text = """
        Consolidated Statements of Operations
        Quarter Ended
        Dollars in thousands, except per-share amounts
        Net sales | $ | 500,000 | $ | 450,000 | 11.1%
        Non-GAAP diluted earnings per share | $2.00 | $1.80
        Net loss per common share - diluted | $ | (0.25) | $ | 0.10
        """
        metrics = parse_quarterly_release_metrics(text)

        self.assertEqual(metrics.revenue.current, Decimal("500000"))
        self.assertEqual(metrics.revenue.prior, Decimal("450000"))
        self.assertEqual(metrics.revenue.unit, "thousand")
        self.assertEqual(metrics.gaap_diluted_eps.current, Decimal("-0.25"))
        self.assertEqual(metrics.gaap_diluted_eps.prior, Decimal("0.10"))

    def test_parses_bare_diluted_eps_row_before_share_count_section(self) -> None:
        text = """
        Consolidated Statements of Income (Unaudited)
        Three Months and Fiscal Year Ended
        (Amounts in millions, except per-share and share data)
        Total revenue | 95,723 | 86,156 | 303,154 | 275,235
        NET INCOME PER COMMON SHARE:
        Basic | $ | 6.75 | $ | 5.88 | $ | 20.78 | $ | 18.24
        Diluted | $ | 6.75 | $ | 5.87 | $ | 20.76 | $ | 18.21
        Shares used in calculation (000's):
        Basic | 443,975 | 444,007 | 443,953 | 443,985
        Diluted | 444,364 | 444,706 | 444,427 | 444,803
        """
        metrics = parse_quarterly_release_metrics(text)

        self.assertEqual(metrics.gaap_diluted_eps.current, Decimal("6.75"))
        self.assertEqual(metrics.gaap_diluted_eps.prior, Decimal("5.87"))
        self.assertEqual(
            metrics.gaap_diluted_eps.source_line,
            "Diluted | $ | 6.75 | $ | 5.87 | $ | 20.76 | $ | 18.21",
        )

    def test_rejects_bare_diluted_share_count_row(self) -> None:
        text = """
        Consolidated Statements of Income (Unaudited)
        Three Months Ended
        Total revenue | 1,250 | 1,000
        EARNINGS PER SHARE:
        Basic | $ | 1.10 | $ | 1.00
        Weighted-average common shares outstanding:
        Basic | 100,000 | 99,000
        Diluted | 101,000 | 100,000
        """
        with self.assertRaisesRegex(DeskError, "GAAP diluted EPS"):
            parse_quarterly_release_metrics(text)

    def test_parses_quarterly_eps_under_a_standalone_diluted_heading(self) -> None:
        text = """
        Condensed Consolidated Statement of Income
        (in millions, except per share amounts, unaudited)
        12 Weeks Ended | 36 Weeks Ended
        9/5/2026 | 9/6/2025 | 9/5/2026 | 9/6/2025
        Net Revenue | $ | 25,274 | $ | 23,937 | $ | 68,898 | $ | 64,582
        Diluted
        Net income attributable to PepsiCo per common share | $ | 2.23 | $ | 1.90 | $ | 6.10 | $ | 4.15
        Weighted-average common shares outstanding | 1,367 | 1,372 | 1,369 | 1,373
        Core EPS | $2.34 | $2.29
        """

        metrics = parse_quarterly_release_metrics(text)

        self.assertEqual(metrics.revenue.current, Decimal("25274"))
        self.assertEqual(metrics.gaap_diluted_eps.current, Decimal("2.23"))
        self.assertEqual(metrics.gaap_diluted_eps.prior, Decimal("1.90"))
        self.assertIn("Net income attributable to PepsiCo", metrics.gaap_diluted_eps.source_line)
        with self.assertRaisesRegex(DeskError, "GAAP diluted EPS"):
            parse_quarterly_release_metrics(text.replace("        Diluted\n", "        Core EPS\n        Diluted\n"))

    def test_rejects_bare_diluted_row_in_adjusted_eps_section(self) -> None:
        text = """
        Consolidated Statements of Operations
        Three Months Ended
        Revenue | $ | 900 | $ | 800
        Adjusted earnings per share:
        Diluted | $ | 1.20 | $ | 1.00
        """
        with self.assertRaisesRegex(DeskError, "GAAP diluted EPS"):
            parse_quarterly_release_metrics(text)

    def test_rejects_release_with_only_adjusted_diluted_eps(self) -> None:
        text = """
        Consolidated Statements of Operations
        Three Months Ended
        Revenue | $ | 900 | $ | 800
        Adjusted diluted EPS | $ | 1.20 | $ | 1.00
        """
        with self.assertRaisesRegex(DeskError, "GAAP diluted EPS"):
            parse_quarterly_release_metrics(text)

    def test_formats_required_step_6_output(self) -> None:
        text = """
        Consolidated Statements of Income
        Three Months Ended
        (Dollars in millions, except per-share data)
        Revenues | $ | 120 | $ | 100
        Earnings per common share - diluted | $ | 3.00 | $ | 2.00
        """
        lines = format_quarterly_release_metrics(
            parse_quarterly_release_metrics(text),
            "0000000000-26-000123",
        )

        self.assertIn("Current-quarter revenue: $120 million", lines)
        self.assertIn("Prior-year-quarter revenue: $100 million", lines)
        self.assertIn(
            "Revenue growth arithmetic: ($120 - $100) / $100 = 20.00%",
            lines,
        )
        self.assertIn("Current-quarter GAAP diluted EPS: $3.00", lines)
        self.assertIn("Prior-year-quarter GAAP diluted EPS: $2.00", lines)
        self.assertIn(
            "Source release accession number: 0000000000-26-000123",
            lines,
        )
        self.assertTrue(
            any(line.startswith("Revenue source release line:") for line in lines)
        )
        self.assertTrue(
            any(
                line.startswith("GAAP diluted-EPS source release line:")
                for line in lines
            )
        )


if __name__ == "__main__":
    unittest.main()

"""Presentation and PDF export for an existing, saved desk report."""

from __future__ import annotations

import io
import json
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from urllib.parse import urlparse
from xml.sax.saxutils import escape, quoteattr

from bs4 import BeautifulSoup
from markdown_it import MarkdownIt


RUN_FOLDER = r"DESK_\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}-\d{6}"
MARKDOWN = MarkdownIt("commonmark", {"html": False}).enable("table").disable("image")


def _read_json(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def model_service_message(reason: str) -> str:
    """Translate known model-service failures for the client-facing report."""
    detail = reason.casefold()
    if re.search(r"\b(?:http|error code:)\s*429\b|credit_balance_exhausted|insufficient_quota|rate.limit", detail):
        return "The model service limit was reached. Please try again later."
    if "timed out" in detail and any(word in detail for word in ("model", "genai", "gemini")):
        return "The model service took too long to respond. Please try again."
    return ""


def _saved_team(run_dir: Path, manifest: dict) -> Path | None:
    if not manifest.get("team_run"):
        return None
    team = (run_dir / manifest["team_run"]).resolve()
    return team if team.is_relative_to(run_dir.resolve()) and team.is_dir() else None


def _number(raw) -> Decimal | None:
    try:
        value = Decimal(str(raw))
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


def _money(value: Decimal, *, compact: bool = False) -> str:
    if compact:
        for scale, unit in ((Decimal(10) ** 9, "B"), (Decimal(10) ** 6, "M")):
            if abs(value) >= scale:
                return f"${value / scale:,.3f}".rstrip("0").rstrip(".") + unit
    return f"${value:,.2f}"


def _percent(value: Decimal) -> str:
    if 0 < value < Decimal("0.0001"):
        return "<0.0001%"
    rounded = value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    return f"{rounded:,f}".rstrip("0").rstrip(".") + "%"


def _filings(documents: list[dict]) -> list[dict]:
    result = []
    for item in documents:
        url = item.get("source_url") or ""
        parsed = urlparse(url)
        supported = parsed.scheme == "https" and not parsed.username and parsed.hostname in {
            "www.sec.gov", "sec.gov", "data.sec.gov"
        }
        label = item.get("label", "Filing").replace("8-K_EX-", "Exhibit ")
        result.append({"label": label, "accession": item.get("accession_number", ""), "url": url if supported else ""})
    return result


def _snapshot(worksheet: dict, quarter: dict) -> list[dict]:
    cards = []
    close = _number(worksheet.get("last_eligible_close_usd"))
    if close is not None:
        cards.append({"label": "Last close", "value": _money(close), "detail": worksheet.get("price_date") or ""})
    for key, label in (("revenue", "Quarterly revenue"), ("gaap_diluted_eps", "GAAP diluted EPS")):
        pair = quarter.get(key) or {}
        current = _number(pair.get("current"))
        if current is None:
            continue
        scales = {"thousand": 1_000, "million": 1_000_000, "billion": 1_000_000_000}
        unit = pair.get("unit")
        if key == "revenue" and unit not in scales and not pair.get("fact"):
            continue
        period = pair.get("period_ends") or quarter.get("period_ends") or []
        cards.append({
            "label": label,
            "value": _money(current * scales.get(unit, 1), compact=key == "revenue"),
            "detail": f"Quarter ended {period[0]}" if period else "Reported quarter",
        })
    pct = _number(worksheet.get("purchase_size_percent"))
    volume = _number(worksheet.get("median_daily_dollar_volume_usd"))
    if pct is not None and volume is not None:
        cards.append({
            "label": "Order size vs. daily volume",
            "value": _percent(pct),
            "detail": f"Median daily dollar volume {_money(volume, compact=True)}",
        })
    return cards


def _filing_analysis(quarter: dict, decision: dict) -> str:
    """Publish period-labeled filing evidence independently of the analyst draft."""
    text = []
    for card in _snapshot({}, quarter):
        key = "revenue" if card["label"] == "Quarterly revenue" else "gaap_diluted_eps"
        pair = quarter[key]
        current, prior = _number(pair.get("current")), _number(pair.get("prior"))
        periods = pair.get("period_ends") or quarter.get("period_ends") or []
        change = ""
        if len(periods) == 2 and current is not None and prior is not None and prior > 0:
            growth = (current - prior) / prior * 100
            change = f". Change versus the quarter ended {periods[1]}: {growth:+.1f}%"
        text.append(f"- **{card['label']}** was {card['value']} ({card['detail'].lower()}){change}.")
    review = decision.get("recommendation") or {}
    evidence = review.get("quarterly_deciding_evidence") or review.get("quarterly_operating_income") or review.get("evidence")
    if evidence and evidence.get("accession"):
        current, prior = evidence["current"], evidence["prior"]
        this_quarter, prior_quarter = evidence["periods"]
        growth = Decimal(evidence["growth_percent"])
        measure = evidence.get("measure_label", "GAAP operating income")
        text.append(
            f"- **{measure}** was {current} {evidence['unit']} for the quarter ended {this_quarter}, "
            f"versus {prior} {evidence['unit']} for the quarter ended {prior_quarter} ({growth:+.1f}%). "
            f"Earnings release accession {evidence['accession']}, saved line {evidence['line']}."
        )
    return "\n".join(text)


def _finding(worksheet_text: str) -> dict:
    match = re.search(r"^Insight:\s*(.+)$", worksheet_text, re.MULTILINE)
    if not match or match[1].startswith("No "):
        return {}
    text = match[1].replace("**", "")
    citation = re.search(r"\s*\[([^\]]*accession[^\]]*)\]\.?$", text)
    return {"text": text[:citation.start()].strip() if citation else text,
            "citation": citation[1] if citation else ""}


def _spinoff_status(run_dir: Path, manifest: dict, worksheet: dict, tracker: dict) -> dict:
    picker = _read_json(run_dir / "picker.json")
    if manifest.get("screen") and not manifest.get("ticker"):
        return {"status": "No company selected", "detail": "The screen finished without a ranked candidate."}
    record = _read_json(run_dir / "selected_registry_record.json")
    if tracker or record.get("classification") == "spinoff":
        if worksheet.get("low_value_per_share_usd") is None:
            return {"status": "Valuation pending", "detail": "The saved evidence is missing comparable cash flow or diluted shares."}
        if worksheet.get("last_eligible_close_usd") is None:
            return {"status": "Price comparison pending", "detail": "The worksheet has a value estimate and needs an eligible closing price."}
        return {"status": "Valuation available", "detail": worksheet.get("view", "")}
    registry = manifest.get("registry_path")
    if registry and not Path(registry).is_file() and not picker:
        return {"status": "Screen unavailable", "detail": "The saved registry could not be opened."}
    return {"status": "Not applicable", "detail": "This run has no matching spinoff record."}


def build_brief(run_dir: Path, report: str, ticker: str, *, fallback: bool = False, published: bool = False) -> dict:
    """Read saved results only. Missing evidence never becomes a zero or a pass."""
    manifest = _read_json(run_dir / "run_manifest.json")
    fallback_manifest = _read_json(run_dir / "fallback_manifest.json") if fallback else {}
    team = run_dir if published else _saved_team(run_dir, manifest)
    if fallback:
        for name in fallback_manifest.get("saved_filing_evidence", []):
            if Path(name).name == "manifest.json":
                team = _saved_team(run_dir, {"team_run": str(Path(name).parent)})
                break
    issuer = _read_json(team / "manifest.json") if team else {}
    worksheet = _read_json(team / "worksheet.json") if team and not fallback else {}
    worksheet_text = _read_text(team / "worksheet.md") if team and not fallback else ""
    evidence = _read_json(team / "quarterly_release_evidence.json") if team else {}
    quarter = evidence.get("resolved") or {}
    verification = _read_json(team / "nodes" / "06_verifier_output.json") if team and not fallback else {}
    tracker = _read_json(run_dir / "decision_tracker.json")
    screen = ticker == "SCREEN"
    company = issuer.get("company", {}).get("name") or ticker
    if company.isupper() and len(company) > len(ticker):
        company = company.title()
    status = {} if fallback or published else _spinoff_status(run_dir, manifest, worksheet, tracker)
    filing_only = _read_json(run_dir / "filing_only.json")
    decision = {}
    analysis = ""
    outcome = ""
    failure = ""
    if published:
        from desk_scenarios import published_scenario_analysis

        decision = published_scenario_analysis(run_dir, ticker, worksheet, issuer)
        heading = "## Client recommendation\n"
        _, separator, body = report.partition(heading)
        if separator:
            summary, next_heading, remainder = body.partition("\n## ")
            outcome = heading + summary
            analysis = next_heading.lstrip() + remainder
            if decision.get("scenarios") and analysis.startswith("## Scenario results\n"):
                _, next_heading, remainder = analysis.partition("\n## ")
                analysis = next_heading.lstrip() + remainder
        else:
            analysis = report
    elif fallback:
        original = fallback_manifest.get("failure", {}).get("reason", "")
        failure = model_service_message(original) or "The analysis could not finish. This report shows the saved evidence."
        analysis = re.sub(r"(?mi)^- Sanitized error:[^\n]*\n?", "", report)
    elif team and not screen:
        from desk_decision import client_recommendation, decision_analysis

        registry_row = _read_json(run_dir / "selected_registry_record.json")
        decision = _read_json(run_dir / "decision_analysis.json") or decision_analysis(
            run_dir, team, ticker, spinoff=bool(tracker or registry_row.get("classification") == "spinoff"),
        )
        if filing_only:
            details = _read_json(run_dir / "failure.json")
            failure = model_service_message(details.get("stderr") or details.get("stdout") or "")
            failure = failure or "The analysis could not finish. This report shows the saved filing figures."
        else:
            outcome = client_recommendation(decision.get("recommendation") or {})
        analysis = _filing_analysis(quarter, decision)
    checks = quarter.get("checks", {})
    match = re.match(RUN_FOLDER, run_dir.name)
    issuer_date = str(issuer.get("run_started") or "")[:10]
    run_date = issuer_date if re.fullmatch(r"\d{4}-\d{2}-\d{2}", issuer_date) else (match[0][5:15] if match else "")
    count = verification.get("counts")
    return {
        "title": "Spinoff screen" if screen else company,
        "ticker": ticker,
        "date": run_date,
        "coverage": "Saved live report" if published else "Saved fallback" if fallback else "Filing-only report" if filing_only else "Run complete",
        "failure": failure,
        "outcome_html": MARKDOWN.render(outcome),
        "metrics": _snapshot(worksheet, quarter),
        "finding": _finding(worksheet_text),
        "spinoff": status,
        "quarterly": [
            {"label": label, "detail": checks[key]}
            for key, label in (("revenue", "Revenue"), ("gaap_diluted_eps", "GAAP diluted EPS"))
            if checks.get(key)
        ],
        "verification": count if isinstance(count, dict) else None,
        "claims": [
            {"id": claim.get("claim_id", ""), "statement": claim.get("statement", ""),
             "reported": claim.get("reported", ""), "mark": claim.get("final_mark", ""),
             "reason": claim.get("semantic_explanation") or claim.get("deterministic_reason", ""),
             "correction": claim.get("corrected_value", "")}
            for claim in verification.get("claims", [])
        ],
        "filings": _filings(issuer.get("documents", [])),
        "tracker": tracker,
        "decision": decision,
        "scenario": _read_json(run_dir / "hypothetical_scenario.json"),
        "analysis_html": MARKDOWN.render(analysis),
        "worksheet_html": MARKDOWN.render(worksheet_text) if tracker or status.get("status") in {"Valuation available", "Valuation pending", "Price comparison pending"} else "",
    }


_PDF_TRANSLATION = str.maketrans({"–": "-", "—": "-", "‑": "-", "−": "-", "\u202f": " ", "\u00a0": " "})


def render_pdf(brief: dict) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    stream = io.BytesIO()
    ink, muted, accent, pale = map(colors.HexColor, ("#2b1739", "#66546f", "#653a78", "#f5eaf7"))
    document = SimpleDocTemplate(stream, pagesize=letter, leftMargin=50, rightMargin=50,
                                 topMargin=54, bottomMargin=52, title=brief["title"] + " | Equity research desk",
                                 author="Three Musketeers")
    styles = {
        "body": ParagraphStyle("body", fontName="Helvetica", fontSize=10, leading=15, textColor=ink, spaceAfter=6),
        "small": ParagraphStyle("small", fontName="Helvetica", fontSize=8.5, leading=12.5, textColor=muted),
        "title": ParagraphStyle("title", fontName="Times-Bold", fontSize=31, leading=34, textColor=ink, spaceAfter=7),
        "heading": ParagraphStyle("heading", fontName="Helvetica-Bold", fontSize=12, leading=16, textColor=accent, spaceBefore=16, spaceAfter=6, keepWithNext=True),
        "value": ParagraphStyle("value", fontName="Helvetica-Bold", fontSize=15, leading=20, textColor=ink),
    }

    def safe(text) -> str:
        return escape(str(text).translate(_PDF_TRANSLATION))

    def line(text, style="body"):
        return Paragraph(safe(text), styles[style])

    def heading(text):
        return line(text, "heading")

    title = brief["title"]
    ticker = brief["ticker"]
    if ticker not in {title, "SCREEN"}:
        title += f" ({ticker})"
    story = [line(title, "title"), line("  |  ".join(filter(None, (brief["date"], brief["coverage"]))), "small")]
    if brief.get("failure"):
        story.append(line(brief["failure"]))
    if brief.get("outcome_html"):
        opening = BeautifulSoup(brief["outcome_html"], "html.parser")
        for block in opening.find_all(recursive=False):
            if block.name == "h2":
                story.append(heading(block.get_text(" ", strip=True)))
            elif block.name == "ul":
                story.extend(line("- " + item.get_text(" ", strip=True)) for item in block.find_all("li", recursive=False))
            else:
                story.append(line(block.get_text(" ", strip=True), "value" if block.string and block.strong else "body"))
    decision = brief.get("decision") or {}
    if scenarios := decision.get("scenarios"):
        story.append(heading("AI scenario cards"))
        story.append(line("AI proposed the assumptions. The desk calculated the impact of each case."))
        for scenario in scenarios:
            items = [heading(scenario["title"]), line(scenario["mechanism"])]
            items.extend(line(assumption, "small") for assumption in scenario["assumptions"])
            if scenario.get("cash_flow_change_millions") is not None:
                items.append(line(f"Annual owner cash flow: {scenario['cash_flow_change_millions']:+,.2f} million USD."))
            if scenario.get("median_value") is not None:
                items.append(line(
                    f"Median value: ${scenario['median_value']:,.2f} per share "
                    f"({scenario['median_change']:+,.2f} USD). "
                    f"{scenario['share_above_close']:.1%} of modeled values exceed the saved close."
                ))
                if parts := scenario.get("median_change_breakdown"):
                    items.append(line(
                        f"Cash flow first {parts['cash_flow_first']:+,.2f} USD per share. "
                        f"Return or growth effect after that {parts['return_and_growth_after']:+,.2f} USD per share."
                    ))
            else:
                items.append(line(scenario["reason"]))
            items.append(line("Next filing to check. " + scenario["watch"], "small"))
            story.append(KeepTogether(items))
    if brief["metrics"]:
        cards = [
            [line(card["label"], "small"), line(card["value"], "value"), line(card["detail"], "small")]
            for card in brief["metrics"]
        ]
        table = Table([cards], colWidths=[document.width / len(cards)] * len(cards))
        table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), pale), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                   ("TOPPADDING", (0, 0), (-1, -1), 10), ("BOTTOMPADDING", (0, 0), (-1, -1), 10)]))
        story.extend([Spacer(1, 15), table])
    if brief["finding"]:
        story.extend([heading("Key finding"), line(brief["finding"]["text"]),
                      line(brief["finding"]["citation"], "small")])
    if decision:
        valuation = decision["valuation"]
        story.append(heading("Probabilistic valuation"))
        if valuation["status"] == "available":
            current = valuation["current"]
            price = _money(Decimal(str(valuation["price"])))
            story.append(line(f"{current['probability_above_price']:.1%} of modeled values exceed {price} as of {valuation['price_date']}."))
            story.append(line(f"P10 to P90: ${current['p10']:,.2f} to ${current['p90']:,.2f} per share under the saved assumptions.", "small"))
            story.append(line(f"Cash-flow basis: {valuation['basis']['accession']} ({valuation['basis']['end']}).", "small"))
            if previous := valuation.get("previous"):
                story.append(line(f"Previous filing at the same price and draws: {previous['probability_above_price']:.1%} above price.", "small"))
        else:
            story.append(line("Evidence needed for a price comparison. " + valuation["reason"]))
        historical = decision.get("historical_base_rate")
        if historical:
            story.append(heading("CRSP historical base rate"))
            if historical["status"] == "available":
                story.append(line(f"{historical['beaten']} of {historical['completed']} ({historical['rate']:.1%}) beat {historical['benchmark']} over 12 months. Data through {historical['through_date']}."))
            else:
                story.append(line(historical["reason"]))
    if brief["spinoff"]:
        story.extend([heading("Spinoff valuation" if ticker != "SCREEN" else "Screen result"),
                      line(brief["spinoff"]["status"]), line(brief["spinoff"]["detail"], "small")])
    if brief["tracker"]:
        tracker = brief["tracker"]
        story.append(heading("Spinoff Decision Tracker"))
        if tracker.get("display_hurdle_usd_millions") is not None:
            story.append(line(f"Required annual owner cash flow: ${tracker['display_hurdle_usd_millions']} million"))
        for key in ("view", "trigger"):
            if tracker.get(key):
                story.append(line(tracker[key]))
    if brief["scenario"]:
        example = brief["scenario"]
        story.extend([heading("Saved hypothetical scenario"),
                      line(f"Annual owner cash flow: ${example['scenario_cash_flow_usd_millions']} million. "
                           f"Low-case value per share: {_money(Decimal(example['low_value_per_share_usd']))}.")])
    if brief["quarterly"]:
        story.append(heading("Quarterly evidence"))
        for item in brief["quarterly"]:
            story.append(Paragraph(f"<b>{safe(item['label'])}</b> &nbsp; {safe(item['detail'])}.", styles["body"]))
    if brief["verification"] is not None:
        story.append(heading("Verifier marks"))
        story.append(line("  |  ".join(f"{brief['verification'].get(mark, 0)} {mark}"
                                      for mark in ("correct", "wrong", "unsupported"))))
    if brief["filings"]:
        story.append(heading("SEC filing sources"))
        for filing in brief["filings"]:
            label = safe(f"{filing['label']}  {filing['accession']}")
            if filing["url"]:
                label = f"<link href={quoteattr(filing['url'])} color='#653a78'>{label}</link>"
            story.append(Paragraph(label, styles["body"]))
    if brief.get("candidates"):
        story.append(heading("Screen candidates"))
        for candidate in brief["candidates"]:
            status = f"Score {candidate['total_score']}" if candidate["rankable"] else "Unranked"
            story.append(KeepTogether([line(f"{candidate['company']}  |  {status}"), *[
                line(f"{reason}. {next_check}", "small") for reason, next_check in candidate["checks"]
            ], Spacer(1, 6)]))

    for title, formatted in (
        ("Saved fallback evidence" if brief["coverage"] == "Saved fallback" else "Research analysis", brief["analysis_html"]),
        ("Spinoff valuation worksheet", brief["worksheet_html"]),
    ):
        if not formatted:
            continue
        story.extend([PageBreak(), heading(title)])
        for block in BeautifulSoup(formatted, "html.parser").find_all(recursive=False):
            if block.name in {"h1", "h2", "h3", "h4"}:
                story.append(heading(block.get_text(" ", strip=True)))
            elif block.name in {"ul", "ol"}:
                for index, item in enumerate(block.find_all("li", recursive=False), start=1):
                    prefix = f"{index}. " if block.name == "ol" else "- "
                    story.append(line(prefix + item.get_text(" ", strip=True)))
            elif block.name == "table":
                rows = block.find_all("tr")
                labels = [cell.get_text(" ", strip=True) for cell in rows[0].find_all("th")] if rows else []
                for row in rows[1:] if labels else rows:
                    cells = [cell.get_text(" ", strip=True) for cell in row.find_all("td")]
                    values = [f"{labels[i]}: {text}" if i < len(labels) else text
                              for i, text in enumerate(cells) if text]
                    if values:
                        story.append(line("  |  ".join(values)))
            elif text := block.get_text(" ", strip=True):
                story.append(line(text))

    def page_chrome(canvas, doc):
        width, height = letter
        canvas.setFillColor(accent)
        canvas.setFont("Helvetica-Bold", 9)
        canvas.drawString(doc.leftMargin, height - 31, "THREE MUSKETEERS  /  EQUITY RESEARCH DESK")
        canvas.setStrokeColor(pale)
        canvas.line(doc.leftMargin, height - 39, width - doc.rightMargin, height - 39)
        canvas.line(doc.leftMargin, 41, width - doc.rightMargin, 41)
        canvas.setFillColor(muted)
        canvas.setFont("Helvetica", 8)
        canvas.drawString(doc.leftMargin, 28, ticker)
        canvas.drawRightString(width - doc.rightMargin, 28, str(canvas.getPageNumber()))

    document.build(story, onFirstPage=page_chrome, onLaterPages=page_chrome)
    return stream.getvalue()

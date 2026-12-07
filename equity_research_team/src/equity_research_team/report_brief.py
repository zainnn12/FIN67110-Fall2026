"""Presentation and PDF export for an existing, saved desk report."""

from __future__ import annotations

import io
import json
import re
from decimal import Decimal, InvalidOperation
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
    return f"{value:,.4f}".rstrip("0").rstrip(".") + "%"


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


def build_brief(run_dir: Path, report: str, ticker: str, *, fallback: bool = False) -> dict:
    """Read saved results only. Missing evidence never becomes a zero or a pass."""
    manifest = _read_json(run_dir / "run_manifest.json")
    fallback_manifest = _read_json(run_dir / "fallback_manifest.json") if fallback else {}
    team = _saved_team(run_dir, manifest)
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
    status = {} if fallback else _spinoff_status(run_dir, manifest, worksheet, tracker)
    analyst_text = _read_text(team / "equity_research_report.md") if team and not fallback else ""
    analyst_text = re.sub(r"\A.*?(?=^# Equity Research Report)", "", analyst_text, flags=re.S | re.M)
    decision = {}
    if team and not fallback and not screen:
        from desk_decision import decision_analysis, without_advisor_report

        registry_row = _read_json(run_dir / "selected_registry_record.json")
        decision = _read_json(run_dir / "decision_analysis.json") or decision_analysis(
            run_dir, team, ticker, spinoff=bool(tracker or registry_row.get("classification") == "spinoff"),
        )
        analyst_text = without_advisor_report(analyst_text)
    checks = quarter.get("checks", {})
    match = re.match(RUN_FOLDER, run_dir.name)
    issuer_date = str(issuer.get("run_started") or "")[:10]
    run_date = issuer_date if re.fullmatch(r"\d{4}-\d{2}-\d{2}", issuer_date) else (match[0][5:15] if match else "")
    count = verification.get("counts")
    return {
        "title": "Spinoff screen" if screen else company,
        "ticker": ticker,
        "date": run_date,
        "coverage": "Saved fallback" if fallback else "Run complete",
        "failure": fallback_manifest.get("failure", {}).get("reason", ""),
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
        "analysis_html": MARKDOWN.render(report if fallback else analyst_text),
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
    decision = brief.get("decision") or {}
    if decision:
        review = decision["recommendation"]
        story.append(heading("Recommendation evidence"))
        if review["status"] == "withheld":
            story.append(line("Recommendation withheld. " + review["reason"]))
        else:
            story.append(line(f"Advisor view: {review['recommendation']}. {review['reason']}"))
        if review.get("accession"):
            story.append(line(f"Accession {review['accession']}, lines {review['line_start']}–{review['line_end']}.", "small"))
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
            story.append(line("Valuation withheld. " + valuation["reason"]))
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

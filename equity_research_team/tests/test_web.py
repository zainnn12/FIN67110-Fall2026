import io
import json
import os
import subprocess
import sys

import equity_research_team.web as web
from pypdf import PdfReader
from equity_research_team.report_brief import build_brief, render_pdf
from equity_research_team.web import (
    FALLBACK_BANNER,
    ONE_DESK,
    PACKAGE_SOURCE_DIR,
    STATIC_DIR,
    WORKSPACE_DIR,
    RunInput,
    build_command,
    build_environment,
)


def test_one_desk_command_uses_fixed_order_and_accepts_screen():
    run_input = RunInput.from_payload({"ticker": "msgr"})
    assert run_input.ticker == "MSGR"
    assert build_command(run_input) == [sys.executable, "-u", str(ONE_DESK), "run", "MSGR"]
    assert build_command(RunInput.from_payload({"ticker": "SCREEN"}))[-1] == "SCREEN"
    assert "--" not in " ".join(build_command(run_input))


def test_page_posts_one_desk_input_and_displays_final_report():
    page = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert "Run joined desk" in page
    assert 'id="ticker"' in page and "MSGR or SCREEN" in page
    assert "one-desk pipeline" in page
    assert "final report" in page
    assert "peers:" not in page and "price:" not in page
    assert "Open saved fallback" in page
    assert FALLBACK_BANNER in page
    assert "Saved fallback report and worksheet" in page
    assert "Download PDF" in page


def test_ordinary_ticker_report_and_pdf_show_applicability_and_accurate_liquidity(tmp_path):
    team = tmp_path / "agent" / "target"
    (team / "nodes").mkdir(parents=True)
    manifest = {"ticker": "TGT", "team_run": str(team.relative_to(tmp_path))}
    (tmp_path / "run_manifest.json").write_text(json.dumps(manifest))
    (team / "manifest.json").write_text(json.dumps({
        "company": {"name": "TARGET CORP"}, "run_started": "2026-12-05T18:43:37-05:00",
        "documents": [{
            "label": "10-Q", "accession_number": "0000027419-26-000053",
            "source_url": "https://www.sec.gov/example.htm",
        }],
    }))
    (team / "worksheet.json").write_text(json.dumps({
        "last_eligible_close_usd": "176.84", "price_date": "2026-12-04",
        "median_daily_dollar_volume_usd": "629693382.475",
        "purchase_size_percent": "0.0015880744944",
    }))
    (team / "worksheet.md").write_text(
        "Owner cash flow: not known.\n"
        "Insight: Sales grew. [earnings release accession 0000027419-26-000051, saved-text line 65].\n"
    )
    (team / "nodes" / "06_verifier_output.json").write_text(json.dumps({
        "counts": {"correct": 0, "wrong": 13, "unsupported": 135},
    }))
    brief = build_brief(tmp_path, "Joined report", "TGT")
    assert brief["spinoff"]["status"] == "Not applicable"
    assert brief["worksheet_html"] == ""
    assert brief["metrics"][-1]["value"] == "0.0016%"
    assert brief["verification"]["wrong"] == 13
    pdf = PdfReader(io.BytesIO(render_pdf(brief)))
    text = "\n".join(page.extract_text() for page in pdf.pages)
    assert "Target Corp (TGT)" in text
    assert "0.0016%" in text
    assert "135 unsupported" in text
    assert "0000027419-26-000051" in text and "0000027419-26-000053" in text
    assert "not known" not in text
    assert pdf.pages[0]["/Annots"][0].get_object()["/A"]["/URI"] == "https://www.sec.gov/example.htm"


def test_missing_spinoff_inputs_and_empty_screen_have_distinct_statuses(tmp_path):
    (tmp_path / "selected_registry_record.json").write_text('{"classification": "spinoff"}')
    brief = build_brief(tmp_path, "Joined report", "MSGR")
    assert brief["spinoff"]["status"] == "Valuation pending"
    (tmp_path / "run_manifest.json").write_text('{"screen": true, "ticker": null}')
    brief = build_brief(tmp_path, "Joined report", "SCREEN")
    assert brief["spinoff"]["status"] == "No company selected"


def test_subprocess_can_import_src_package_from_outside_project(tmp_path):
    environment = build_environment({"PATH": os.environ.get("PATH", "")})
    completed = subprocess.run(
        [sys.executable, "-S", "-c", "import equity_research_team; print(equity_research_team.__file__)"],
        cwd=tmp_path, env=environment, capture_output=True, check=True, text=True,
    )
    package_init = PACKAGE_SOURCE_DIR / "equity_research_team" / "__init__.py"
    assert completed.stdout.strip() == str(package_init)
    assert str(WORKSPACE_DIR) in environment["PYTHONPATH"].split(os.pathsep)


def test_ui_runs_joined_command_and_displays_saved_final_report(tmp_path, monkeypatch):
    run_dir = tmp_path / "desk-run"
    run_dir.mkdir()
    final = run_dir / "final_report.md"
    final.write_text("saved joined report\n")

    class Process:
        stdout = iter([f"Run folder: {run_dir}\n", f"Final report: {final}\n"])
        def wait(self): return 0

    captured = {}
    def fake_popen(command, **kwargs):
        captured["command"] = command
        captured["kwargs"] = kwargs
        return Process()

    monkeypatch.setattr(web.subprocess, "Popen", fake_popen)
    run_input = RunInput.from_payload({"ticker": "NVDA"})
    record = web.RunRecord(run_id="a" * 32)
    web._runs[record.run_id] = record
    try:
        web._run_team(record.run_id, run_input)
        assert captured["command"] == build_command(run_input)
        assert record.status == "complete"
        assert record.report == "saved joined report\n"
        evidence = json.loads((run_dir / "ui_evidence.json").read_text())
        assert evidence["status"] == "complete"
        assert evidence["report_path"] == str(final)
    finally:
        web._runs.pop(record.run_id, None)


def test_ui_preserves_exact_joined_command_failure(tmp_path, monkeypatch):
    run_dir = tmp_path / "failed-run"
    run_dir.mkdir()
    class Process:
        stdout = iter([f"Run folder: {run_dir}\n", "ERROR: credit_balance_exhausted\n"])
        def wait(self): return 1
    monkeypatch.setattr(web.subprocess, "Popen", lambda *a, **k: Process())
    record = web.RunRecord(run_id="b" * 32)
    web._runs[record.run_id] = record
    try:
        web._run_team(record.run_id, RunInput.from_payload({"ticker": "NVDA"}))
        assert record.status == "failed"
        assert any(x.get("message") == "ERROR: credit_balance_exhausted" for x in record.events)
    finally:
        web._runs.pop(record.run_id, None)


def test_saved_fallback_path_reads_files_without_subprocess_or_external_call(
    tmp_path, monkeypatch
):
    run_dir = tmp_path / "DESK_saved"
    run_dir.mkdir()
    (run_dir / "fallback_report.md").write_text("fallback report\n\n- Sanitized error: HTTP 429 `credit_balance_exhausted`.\n")
    (run_dir / "fallback_worksheet.md").write_text("fallback worksheet\n")
    (run_dir / "failure.json").write_text('{"preserved": true}\n')
    (run_dir / "fallback_manifest.json").write_text(json.dumps({
        "failure": {"reason": "HTTP 429 credit_balance_exhausted"},
        "not_produced": ["joined_final_report", "investment_view"],
    }))
    monkeypatch.setitem(web.FALLBACK_RUNS, "NVDA", run_dir)
    monkeypatch.setattr(
        web.subprocess,
        "Popen",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("fallback path must not start a subprocess")
        ),
    )
    monkeypatch.setattr(web, "WORKSPACE_DIR", tmp_path)

    record = web.RunRecord(run_id="c" * 32)
    web._runs[record.run_id] = record
    try:
        web._load_saved_fallback(record.run_id, "NVDA")
        assert record.status == "fallback"
        assert "HTTP 429 `credit_balance_exhausted`." in record.report
        event = record.events[-1]
        assert event["kind"] == "fallback"
        assert event["banner"] == FALLBACK_BANNER
        assert event["ticker"] == "NVDA"
        assert event["saved_run"] == "DESK_saved"
        assert event["failure_reason"] == "The model service limit was reached. Please try again later."
        assert event["brief"]["failure"] == event["failure_reason"]
        assert "credit_balance_exhausted" not in event["brief"]["analysis_html"]
        assert event["missing_outputs"] == ["joined_final_report", "investment_view"]
        evidence = json.loads((run_dir / "fallback_ui_evidence.json").read_text())
        assert evidence["status"] == "fallback_displayed"
        assert evidence["failure_reason"] == "HTTP 429 credit_balance_exhausted"
        assert evidence["network_calls"] == 0
        assert evidence["model_calls"] == 0
        assert evidence["live_joined_report_succeeded"] is False
    finally:
        web._runs.pop(record.run_id, None)


def test_saved_fallback_rejects_ticker_without_declared_package():
    record = web.RunRecord(run_id="d" * 32)
    web._runs[record.run_id] = record
    try:
        try:
            web._load_saved_fallback(record.run_id, "MSGR")
        except ValueError as exc:
            assert "only for NVDA and WMT" in str(exc)
        else:
            raise AssertionError("an undeclared fallback ticker must fail")
    finally:
        web._runs.pop(record.run_id, None)


def test_report_uses_filing_periods_instead_of_unchecked_analyst_draft(tmp_path):
    team = tmp_path / "team"
    team.mkdir()
    (tmp_path / "run_manifest.json").write_text('{"team_run":"team","ticker":"MFP"}')
    (team / "manifest.json").write_text('{"company":{"ticker":"MFP"}}')
    (team / "equity_research_report.md").write_text("FY 2026 revenue was $700 million or $229 million.")
    (team / "quarterly_release_evidence.json").write_text(json.dumps({"resolved": {
        "revenue": {"current": "228.9", "prior": "202.3", "unit": "million",
                    "period_ends": ["2026-10-03", "2025-09-27"]},
    }}))
    brief = build_brief(tmp_path, "Saved final report", "MFP")
    assert "Quarterly revenue" in brief["analysis_html"]
    assert "$228.9M" in brief["analysis_html"]
    assert "2026-10-03" in brief["analysis_html"]
    assert "+13.1%" in brief["analysis_html"]
    assert "$700 million" not in brief["analysis_html"]


def test_published_copart_report_puts_hold_and_reasons_before_metrics():
    folder = web.WORKSPACE_DIR / "runs" / "live" / "CPRT_2026-12-01"
    brief = build_brief(folder, (folder / "CPRT_LIVE_REPORT.md").read_text(), "CPRT", published=True)
    assert brief["coverage"] == "Saved live report"
    assert "<strong>Hold</strong>" in brief["outcome_html"]
    for value in ("$32 million", "4.8%", "15.4%"):
        assert value in brief["outcome_html"]
    assert "December 1 live record" in brief["analysis_html"]
    decision = brief["decision"]
    assert len(decision["valuation"]["current"]["values"]) == 5000
    assert decision["valuation"]["basis"]["cash_flow"] == "1385373000"
    assert [round(card["cash_flow_change_millions"], 2) for card in decision["scenarios"]] == [-69.27, -25.4, 24.0]
    assert [card["median_value"] for card in decision["scenarios"]] == [14.93, 17.27, 17.90]
    rate_card = decision["scenarios"][0]
    assert round(sum(rate_card["median_change_breakdown"].values()), 2) == rate_card["median_change"]
    pages = PdfReader(io.BytesIO(render_pdf(brief))).pages
    assert "Hold" in pages[0].extract_text()
    exported = "\n".join(page.extract_text() for page in pages)
    assert exported.index("Hold") < exported.index("AI scenario cards") < exported.index("Last close")
    assert "Probabilistic valuation" in exported

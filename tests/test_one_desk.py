import json
import sys
from pathlib import Path

import pytest

import one_desk
from one_desk import (DeskRunError, assemble_final, finalize_outputs, replay, run_command,
                      run_desk, saved_form10_evidence)


def test_non_registry_ticker_has_not_applicable_spinoff_sections(tmp_path):
    report = assemble_final(tmp_path, None, None, "UNLISTED", None)
    assert "Ticker: UNLISTED" in report
    assert "## Spinoff screen\nnot applicable" in report
    assert "not applicable: screen has no ranked ticker." in report


def test_execution_order_is_code_defined_and_not_model_selected():
    source=Path(one_desk.__file__).read_text()
    seeker=source.index('run_command("seeker"')
    team=source.index('run_command("agent_team"')
    worksheet=source.index('run_command("worksheet"')
    guard=source.index('final=finalize_outputs',worksheet)
    assert seeker < team < worksheet < guard
    assert "OpenAIRoleClient" not in source and "OpenAI" not in source
    assert '"model_calls":0' in source


@pytest.mark.parametrize("result_first", [False, True])
def test_replay_is_byte_identical_and_file_only(tmp_path, monkeypatch, result_first):
    import requests
    run_dir = tmp_path / "saved-run"
    run_dir.mkdir()
    (run_dir / "decision_analysis.json").write_text(json.dumps({"recommendation": {
        "status": "deciding number supported", "recommendation": "Hold", "accession": "0000000001-26-000001",
        "evidence": {"current": "120", "prior": "100", "unit": "USD thousands",
                     "measure_label": "GAAP operating income", "periods": ["2026-09-30", "2025-09-30"], "line": 10},
    }}))
    report = assemble_final(run_dir, None, None, "UNLISTED", None, result_first=result_first)
    if result_first:
        assert report.index("**Hold**") < report.index("Filings read")
    else:
        assert report.startswith("Filings read")
    (run_dir / "final_report.md").write_text(report)
    (run_dir / "run_manifest.json").write_text(json.dumps({
        "ticker": "UNLISTED", "team_run": None, "worksheet": None,
        "registry_path": None, "final_report": str(run_dir / "final_report.md"),
        **({"report_format": "result-first"} if result_first else {}),
    }))
    def no_network(*args, **kwargs):
        raise AssertionError("replay attempted network access")
    monkeypatch.setattr(requests.sessions.Session, "request", no_network)
    assert replay(run_dir)
    proof = json.loads((run_dir / "replay" / "replay_proof.json").read_text())
    assert proof["network_calls"] == 0
    assert proof["model_calls"] == 0
    assert proof["byte_identical"] is True

def test_saved_form10_selection_requires_registry_accession_match():
    record={"classification_filing":{"accession":"0001193125-26-409182","form":"10-12B/A"}}
    path,accession=saved_form10_evidence("MSGR",record)
    assert accession == "0001193125-26-409182"
    assert path == Path(one_desk.__file__).parent/"runs"/"lab07"/"MSGR_evidence"/"Form10_0001193125-26-409182_information.txt"
    assert path.is_file()
    path,accession=saved_form10_evidence("MSGR",{"classification_filing":{"accession":"wrong","form":"10-Q"}})
    assert path is None and accession is None


def test_screen_empty_report_and_manifest_are_not_applicable(tmp_path):
    report = assemble_final(tmp_path, None, None, "not applicable", None)
    assert "Ticker: NOT APPLICABLE" in report
    assert "## Spinoff screen\nnot applicable" in report


def test_screen_empty_saves_all_part_timings_and_does_not_pick(tmp_path,monkeypatch):
    def fake_run(name,command,run_dir,**kwargs):
        (run_dir/"seeker_timing.json").write_text(json.dumps({"part":"seeker","elapsed_seconds":0.1,"return_code":0}))
        seeker=run_dir/"seeker"/"SEEKER_fixture";seeker.mkdir(parents=True)
        (seeker/"registry.json").write_text(json.dumps({"records":[]}))
        (seeker/"manifest.json").write_text(json.dumps({"ranked_count":0}))
        (seeker/"evaluation_final.json").write_text(json.dumps({"ranked":[]}))
        return f"Run folder: {seeker}\n"
    monkeypatch.setattr(one_desk,"run_command",fake_run)
    final=run_desk("SCREEN",run_root=tmp_path)
    run_dir=final.parent
    manifest=json.loads((run_dir/"run_manifest.json").read_text())
    assert manifest["ticker"] is None and manifest["screen"] is True
    assert json.loads((run_dir/"picker.json").read_text())["status"]=="not applicable"
    assert (run_dir/"deterministic_picker_timing.json").is_file()
    assert (run_dir/"seeker_timing.json").is_file()
    assert (run_dir/"final_assembler_timing.json").is_file()
    assert json.loads((run_dir/"worksheet_hook_timing.json").read_text())["status"].startswith("not applicable")
    assert "not applicable" in final.read_text().lower()


def test_seeded_worksheet_blocks_agent_completion_before_final_report(tmp_path):
    team=tmp_path/"team";team.mkdir()
    run=tmp_path/"desk";run.mkdir()
    (team/"facts.json").write_text(json.dumps({"supported_amount":10}))
    worksheet=team/"worksheet.md"
    worksheet.write_text("Supported amount: 11\n")
    with pytest.raises(ValueError,match="line 1"):
        finalize_outputs(run,team,worksheet,"TST",None)
    assert not (run/"final_report.md").exists()


def test_failed_part_preserves_run_folder_and_exact_error(tmp_path,capsys):
    with pytest.raises(DeskRunError,match="ERROR: seeded failure"):
        run_command("seeded",[sys.executable,"-c","import sys;print('ERROR: seeded failure',file=sys.stderr);sys.exit(7)"],tmp_path)
    record=json.loads((tmp_path/"failure.json").read_text())
    assert record["return_code"]==7
    assert record["stderr"].strip()=="ERROR: seeded failure"
    assert f"Run folder: {tmp_path}" in capsys.readouterr().out


def test_midera_reviewed_form10_drives_price_hurdle_and_chart(tmp_path):
    from desk_decision import probabilistic_valuation
    from worksheet import assemble

    registry = one_desk.registry_row("MFP", one_desk.DEFAULT_REGISTRY)
    evidence, accession = saved_form10_evidence("MFP", registry)
    assert accession == "0001193125-26-241891" and evidence.is_file()
    (tmp_path / "facts.json").write_text("{}")
    (tmp_path / "worksheet_closes.json").write_text(json.dumps({
        "closes": [{"date": "2026-12-04", "close": "48.43"}],
    }))
    worksheet = assemble(tmp_path, "MFP", form10_evidence=evidence, form10_accession=accession)
    worksheet["price_date"] = "2026-12-04"
    assert worksheet["base_owner_cash_flow_usd_millions"] == "16.053"
    assert worksheet["diluted_shares_millions"] == "45.215"
    assert worksheet["period"] == "2024-12-29 to 2026-01-03"
    valuation = probabilistic_valuation("MFP", worksheet, {}, spinoff=True, run_dir=tmp_path)
    assert valuation["status"] == "available"
    assert valuation["current"]["median"] == 4.31
    assert valuation["current"]["above_price"] == 0


def test_analyst_outage_after_sec_collection_keeps_filing_report(tmp_path, monkeypatch):
    def fail_after_filings(name, command, folder, **kwargs):
        if name == "agent_team":
            team = folder / "agent" / "saved-filings"
            team.mkdir(parents=True)
            (team / "manifest.json").write_text('{"company":{"ticker":"TST"},"documents":[]}')
            (team / "facts.json").write_text("{}")
            (team / "quarterly_release_evidence.json").write_text("{}")
            raise DeskRunError("Provider unavailable")
        assert name == "worksheet"
        assert "--filing-only" in command
        worksheet = Path(command[2]) / "worksheet.md"
        worksheet.write_text("Filing-only worksheet.\n")
        return f"Worksheet: {worksheet}\n"

    monkeypatch.setattr(one_desk, "run_command", fail_after_filings)
    final = run_desk("TST", run_root=tmp_path)
    assert "The analyst team did not finish" in final.read_text()
    assert "Verified team report" not in final.read_text()
    assert replay(final.parent)


def test_hona_annual_worksheet_uses_decimal_shares_and_both_depreciation_rows(tmp_path):
    from desk_decision import probabilistic_valuation
    from worksheet import assemble, format_output, worksheet_display

    registry = one_desk.registry_row("HONA", one_desk.DEFAULT_REGISTRY)
    source, accession = saved_form10_evidence("HONA", registry)
    assert accession == "0001628280-26-041399" and source.is_file()
    (tmp_path / "facts.json").write_text("{}")
    (tmp_path / "worksheet_closes.json").write_text(json.dumps({
        "closes": [{"date": "2026-12-04", "close": "164.92"}],
    }))
    result = assemble(tmp_path, "HONA", form10_evidence=source, form10_accession=accession)
    result["price_date"] = "2026-12-04"
    assert result["base_owner_cash_flow_usd_millions"] == "1688"
    assert result["diluted_shares_millions"] == "316.8"
    assert result["inputs"]["depreciation_and_amortization"]["source_lines"] == [3422, 3423]
    assert result["inputs"]["depreciation_and_amortization"]["value"] == "412000000"
    assert result["period"] == "2025-01-01 to 2025-12-31"
    result["display_values"] = worksheet_display(result)
    worksheet = tmp_path / "worksheet.md"
    worksheet.write_text(format_output(result, {}))
    (tmp_path / "worksheet.json").write_text(json.dumps(result))
    from spinoff_worksheet_hook import validate_report
    assert validate_report(worksheet, tmp_path, supplemental_paths=[source])
    valuation = probabilistic_valuation("HONA", result, {}, spinoff=True, run_dir=tmp_path)
    assert valuation["status"] == "available"
    assert valuation["current"]["above_price"] == 0

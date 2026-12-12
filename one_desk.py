#!/usr/bin/env python3
"""Deterministic one-desk pipeline and network-free replay."""
from __future__ import annotations
import argparse, hashlib, json, os, re, shutil, subprocess, sys, time
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT=Path(__file__).resolve().parent
SEEKER=ROOT/"skills"/"spinoff-seeker"/"scripts"/"seeker.py"
WORKSHEET=ROOT/"skills"/"spinoff-worksheet"/"worksheet.py"
TEAM_PROJECT=ROOT/"equity_research_team"
TEAM_SOURCE=TEAM_PROJECT/"src"
sys.path.insert(0, str(WORKSHEET.parent))
from spinoff_tracker import (audit_arrangements, build_decision, compare_trigger, format_decision,
                             prior_decision, read_json, save_json, screen_candidates)

DEFAULT_REGISTRY=ROOT/"lab06_runs/SEEKER_2026-11-20_22-29-06-302032/registry.json"
EASTERN=ZoneInfo("America/New_York")

class DeskRunError(RuntimeError): pass

def create_run_dir(root:Path=ROOT/"runs"/"desk") -> Path:
    stamp=datetime.now(EASTERN).strftime("%Y-%m-%d_%H-%M-%S-%f")
    path=root/f"DESK_{stamp}"
    path.mkdir(parents=True,exist_ok=False)
    return path

def run_command(name,command,run_dir,*,cwd=ROOT,env=None):
    started=time.monotonic()
    child_env = dict(os.environ if env is None else env)
    child_env["PYTHONIOENCODING"] = "utf-8"
    proc=subprocess.run(command,cwd=cwd,env=child_env,encoding="utf-8",capture_output=True)
    elapsed=time.monotonic()-started
    (run_dir/f"{name}_stdout.txt").write_text(proc.stdout,encoding="utf-8")
    (run_dir/f"{name}_stderr.txt").write_text(proc.stderr,encoding="utf-8")
    (run_dir/f"{name}_timing.json").write_text(json.dumps({"part":name,"elapsed_seconds":round(elapsed,6),"return_code":proc.returncode},indent=2)+"\n")
    print(f"Part {name}: {elapsed:.3f} seconds")
    if proc.returncode:
        failure={"part":name,"return_code":proc.returncode,"stdout":proc.stdout,"stderr":proc.stderr,"elapsed_seconds":elapsed}
        (run_dir/"failure.json").write_text(json.dumps(failure,indent=2)+"\n")
        exact=(proc.stderr.strip().splitlines() or proc.stdout.strip().splitlines() or [f"exit code {proc.returncode}"])[-1]
        print(f"Run folder: {run_dir}")
        raise DeskRunError(exact)
    return proc.stdout

def find_team_run(stdout:str) -> Path:
    match=re.search(r"(?m)^Run folder: (.+)$",stdout)
    if not match: raise DeskRunError("Agent team completed without printing its run folder.")
    path=Path(match.group(1).strip()).resolve()
    if not (path/"verified_report.md").is_file(): raise DeskRunError("Agent team run has no mandatory verified report.")
    return path

def saved_filing_team(run_dir: Path, ticker: str) -> Path | None:
    """Recover just the SEC evidence when a later analyst stage fails."""
    teams = [
        team for team in (run_dir / "agent").glob("*")
        if read_json(team / "manifest.json", {}).get("company", {}).get("ticker") == ticker
        and (team / "facts.json").is_file() and (team / "quarterly_release_evidence.json").is_file()
    ]
    return teams[0] if len(teams) == 1 else None


def registry_row(ticker:str,registry_path:Path|None):
    if registry_path is None or not registry_path.is_file(): return None
    ticker = str(ticker or "")
    rows=json.loads(registry_path.read_text(encoding="utf-8")).get("records",[])
    return next((x for x in rows if str(x.get("ticker","")).upper()==ticker.upper()),None)

def saved_form10_evidence(ticker:str,spinoff:dict|None) -> tuple[Path|None,str|None]:
    """Return one accession-matched saved Form 10 information statement, if present."""
    filing=(spinoff or {}).get("classification_filing") or {}
    accession=filing.get("accession")
    if not accession or str(filing.get("form","")) not in {"10-12B","10-12B/A","10-12G","10-12G/A"}:
        return None,None
    path=ROOT/"runs"/"lab07"/f"{ticker.upper()}_evidence"/f"Form10_{accession}_information.txt"
    return (path,accession) if path.is_file() else (None,accession)

def worksheet_supplemental_evidence(team_dir:Path) -> list[Path]:
    path=team_dir/"worksheet.json"
    if not path.is_file(): return []
    data=json.loads(path.read_text(encoding="utf-8"))
    evidence=[]
    for item in data.get("source_evidence",[]):
        candidate=Path(item)
        if not candidate.is_absolute(): candidate=ROOT/candidate
        if candidate.is_file(): evidence.append(candidate)
    return evidence

def assemble_final(run_dir:Path,team_dir:Path|None,worksheet_path:Path|None,ticker:str,spinoff:dict|None,
                   *, result_first: bool = True):
    filing_items=[]
    if team_dir and (team_dir/"manifest.json").is_file():
        filing_items=json.loads((team_dir/"manifest.json").read_text(encoding="utf-8")).get("documents",[])
    first="Filings read: "+("; ".join(f"{x.get('label','filing')} (accession {x.get('accession_number','not known')})" for x in filing_items) if filing_items else "none; no issuer filing was read")
    ticker = str(ticker or "not applicable")
    filing_only = (run_dir / "filing_only.json").is_file()
    team_report = team_dir / "verified_report.md" if team_dir else "not applicable"
    if team_dir and team_dir.is_relative_to(run_dir) and (run_dir / "factor_check_v2.json").is_file():
        team_report = team_dir.relative_to(run_dir) / "verified_report.md"
    if filing_only:
        team_report = "The analyst team did not finish. See the saved filing evidence and worksheet."
    title = ["# Joined desk report", "", f"Ticker: {ticker.upper()}"]
    review = read_json(run_dir / "decision_analysis.json", {}).get("recommendation") if result_first else None
    if review:
        from desk_decision import client_recommendation

        lines = [*title, "", client_recommendation(review).rstrip(), "", first, ""]
    else:
        lines = [first, "", *title, ""]
    lines.extend(["## Spinoff screen", "not applicable" if spinoff is None else f"Registry record: {spinoff.get('company','not known')} ({ticker.upper()}); stage {spinoff.get('stage','not known')}. See the saved registry row for source citations.", "", "## Analyst coverage" if filing_only else "## Verified team report", str(team_report) if filing_only else f"Saved report: {team_report}", "", "## Worksheet view"])
    if worksheet_path and worksheet_path.is_file():
        lines.extend([worksheet_path.read_text(encoding="utf-8").rstrip(),""])
    else:
        lines.append("not applicable: screen has no ranked ticker.")
    if team_dir:
        quarterly = read_json(team_dir / "quarterly_release_evidence.json", {})
        checks = quarterly.get("resolved", {}).get("checks", {})
        if checks:
            lines.extend(["", "## Quarterly evidence", ""])
            for key, label in (("revenue", "Revenue"), ("gaap_diluted_eps", "GAAP diluted EPS")):
                if key in checks:
                    lines.append(f"- {label} — {checks[key]}.")
            evidence_path = team_dir / "quarterly_release_evidence.json"
            if team_dir.is_relative_to(run_dir):
                evidence_path = evidence_path.relative_to(run_dir)
            lines.append(f"\nSaved source comparison: {evidence_path}")
    for artifact in ("screen_next_checks.md", "decision_tracker.md", "factor_check_v2.md", "decision_analysis.md"):
        path = run_dir / artifact
        if path.is_file():
            lines.extend(["", path.read_text(encoding="utf-8").rstrip()])
    lines.extend(["", "The final assembler quotes saved files. It does not recalculate a skill output."])
    return "\n".join(lines)+"\n"

def finalize_outputs(run_dir:Path,team_dir:Path,worksheet_path:Path,ticker:str,spinoff:dict|None):
    from spinoff_worksheet_hook import validate_report
    supplemental=worksheet_supplemental_evidence(team_dir)
    started=time.monotonic()
    validate_report(worksheet_path,team_dir,supplemental_paths=supplemental)
    worksheet_hook_elapsed=time.monotonic()-started
    (run_dir/"worksheet_hook_timing.json").write_text(json.dumps({"part":"worksheet_hook","elapsed_seconds":round(worksheet_hook_elapsed,6),"return_code":0},indent=2)+"\n")
    print(f"Part worksheet_hook: {worksheet_hook_elapsed:.3f} seconds")
    started=time.monotonic()
    report=assemble_final(run_dir,team_dir,worksheet_path,ticker,spinoff)
    final=run_dir/"final_report.md"
    draft = run_dir / ".final_report.tmp"
    draft.write_text(report,encoding="utf-8",newline="\n")
    assembler_elapsed=time.monotonic()-started
    (run_dir/"final_assembler_timing.json").write_text(json.dumps({"part":"final_assembler","elapsed_seconds":round(assembler_elapsed,6),"return_code":0},indent=2)+"\n")
    print(f"Part final_assembler: {assembler_elapsed:.3f} seconds")
    started=time.monotonic()
    # The worksheet has already passed against the original evidence. The final
    # hook also receives the deterministic outputs and exact saved filing quotes.
    supplements = [run_dir / name for name in ("decision_tracker.json", "screen_next_checks.json",
                   "factor_check_v2.json")]
    supplements.extend((run_dir / "separation_sources").glob("*.txt"))
    validate_report(draft,team_dir,supplemental_paths=[*supplemental, *supplements])
    draft.replace(final)
    final_hook_elapsed=time.monotonic()-started
    (run_dir/"final_report_hook_timing.json").write_text(json.dumps({"part":"final_report_hook","elapsed_seconds":round(final_hook_elapsed,6),"return_code":0},indent=2)+"\n")
    print(f"Part final_report_hook: {final_hook_elapsed:.3f} seconds")
    proof={"status":"PASS","worksheet":str(worksheet_path),"final_report":str(final)}
    (run_dir/"hook_result.json").write_text(json.dumps(proof,indent=2)+"\n")
    return final

def save_screen(run_dir, registry, evaluated_dir):
    from seeker import evaluate_snapshot, load_factors, FINAL_FACTORS_PATH

    snapshot = read_json(evaluated_dir / "evaluation_snapshot.json")
    if snapshot is None:
        snapshot = read_json(registry, {"records": []})
        snapshot["run_date"] = read_json(evaluated_dir / "manifest.json", {}).get("run_date")
    evaluation = read_json(evaluated_dir / "evaluation_final.json")
    if evaluation is None or "records" not in evaluation:
        evaluation = evaluate_snapshot(snapshot, load_factors(FINAL_FACTORS_PATH))
    candidates = screen_candidates(snapshot, evaluation)
    for candidate in candidates:
        candidate["screen_date"] = snapshot.get("run_date")
    save_json(run_dir / "screen_next_checks.json", candidates)
    lines = ["## Screen next checks", ""]
    if snapshot.get("run_date"):
        lines.append(f"Saved screen date: {snapshot['run_date']}.")
    if not candidates:
        lines.append("No spinoff candidates in the saved screen.")
    for row in candidates:
        lines.append(f"**{row['company']} ({row['ticker'] or 'ticker unknown'})** — "
                     + (f"ranked, score {row['total_score']}" if row["rankable"] else "unranked"))
        lines.extend(f"- {reason}. {check}" for reason, check in row["checks"])
    (run_dir / "screen_next_checks.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_desk(ticker:str,*,run_root:Path|None=None,registry_path:Path|None=None,
             saved_team:Path|None=None,saved_screen=False,cost_review:Path|None=None) -> Path:
    run_dir=create_run_dir((run_root or ROOT/"runs"/"desk").resolve())
    ticker=ticker.strip().upper()
    screen=ticker=="SCREEN"
    env=dict(os.environ)
    env["CREWAI_STORAGE_DIR"]=str(run_dir/".crewai")
    env["EQUITY_DESK_SEC_CACHE_DIR"]=str(run_dir/"sec_cache")
    current_registry=(registry_path or DEFAULT_REGISTRY).resolve()
    if (saved_screen and not screen) or (saved_team and screen):
        raise DeskRunError("Use a saved screen for SCREEN or a saved team run for one ticker.")
    from factor_check import save_v2_report
    save_v2_report(run_dir)

    selected=ticker
    if screen:
        start=time.monotonic()
        if saved_screen:
            seeker_dir = current_registry.parent
        else:
            out=run_command("seeker",[sys.executable,str(SEEKER),"run","--start-date","2025-11-18","--end-date",date.today().isoformat(),"--output-root",str(run_dir/"seeker")],run_dir,env=env)
            start=time.monotonic()
            seeker_match=re.search(r"(?m)^Run folder: (.+)$",out)
            if not seeker_match: raise DeskRunError("Seeker completed without printing its run folder.")
            seeker_dir=Path(seeker_match.group(1).strip())
            current_registry=seeker_dir/"registry.json"
        save_screen(run_dir, current_registry, seeker_dir)
        manifest=json.loads((seeker_dir/"manifest.json").read_text(encoding="utf-8"))
        ranked=[] if saved_screen else json.loads((seeker_dir/"evaluation_final.json").read_text(encoding="utf-8")).get("ranked",[])
        pick=next((str(x.get("ticker","")) for x in ranked if x.get("ticker")),"")
        (run_dir/"picker.json").write_text(json.dumps({"source_registry":str(current_registry),"ranked_count":manifest.get("ranked_count",0),"selected_ticker":pick or None,"status":"picked" if pick else "not applicable"},indent=2)+"\n")
        picker_elapsed=time.monotonic()-start
        (run_dir/"deterministic_picker_timing.json").write_text(json.dumps({"part":"deterministic_picker","elapsed_seconds":round(picker_elapsed,6),"return_code":0},indent=2)+"\n")
        print(f"Part deterministic_picker: {picker_elapsed:.3f} seconds")
        if not pick:
            for part in ("agent_team","worksheet","worksheet_hook","final_report_hook"):
                (run_dir/f"{part}_timing.json").write_text(json.dumps({"part":part,"elapsed_seconds":0,"status":"not applicable: no ranked ticker"},indent=2)+"\n")
                print(f"Part {part}: 0.000 seconds (not applicable: no ranked ticker)")
            assembler_start=time.monotonic()
            report=assemble_final(run_dir,None,None,"not applicable",None)
            final=run_dir/"final_report.md"; final.write_text(report,encoding="utf-8",newline="\n")
            assembler_elapsed=time.monotonic()-assembler_start
            (run_dir/"final_assembler_timing.json").write_text(json.dumps({"part":"final_assembler","elapsed_seconds":round(assembler_elapsed,6),"return_code":0},indent=2)+"\n")
            print(f"Part final_assembler: {assembler_elapsed:.3f} seconds")
            timings={"seeker":"recorded in seeker_timing.json","deterministic_picker":"recorded in deterministic_picker_timing.json","agent_team":"not applicable","worksheet":"not applicable","worksheet_hook":"not applicable","final_report_hook":"not applicable","final_assembler":"recorded in final_assembler_timing.json"}
            (run_dir/"hook_result.json").write_text(json.dumps({"status":"not applicable: no ranked ticker"},indent=2)+"\n")
            (run_dir/"timings.json").write_text(json.dumps(timings,indent=2)+"\n")
            (run_dir/"run_manifest.json").write_text(json.dumps({"ticker":None,"screen":True,"seeker_run":str(seeker_dir),"team_run":None,"worksheet":None,"registry_path":str(current_registry),"final_report":str(final)},indent=2)+"\n")
            print(f"Run folder: {run_dir}\nFinal report: {final}")
            return final
        selected=pick
    record=registry_row(selected,current_registry)
    if record:
        save_json(run_dir / "selected_registry_record.json", record)
    team_command=[sys.executable,"-u","-m","equity_research_team.main",selected,"--run-root",str(run_dir/"agent")]
    spinoff_date = None
    if record:
        distribution=record.get("facts",{}).get("distribution_date") or {}
        spinoff_date=distribution.get("value")
        if spinoff_date:
            team_command.extend(["--spinoff-date",str(spinoff_date)])
    filing_only = False
    if saved_team:
        saved_team = saved_team.resolve()
        worksheet_data = read_json(saved_team / "worksheet.json", {})
        if worksheet_data.get("ticker") != selected:
            raise DeskRunError("The saved worksheet ticker does not match.")
        for name in ("verified_report.md", "worksheet.md", "worksheet_closes.json", "manifest.json"):
            if not (saved_team / name).is_file():
                raise DeskRunError(f"Saved team evidence requires {name}.")
        team_dir = run_dir / "agent" / saved_team.name
        shutil.copytree(saved_team, team_dir)
        save_json(run_dir / "saved_team_source.json", {"path": str(saved_team), "mode": "saved evidence"})
    else:
        try:
            team_out=run_command("agent_team",team_command,run_dir,cwd=TEAM_PROJECT,env=env)
            team_dir=find_team_run(team_out)
        except DeskRunError:
            team_dir = saved_filing_team(run_dir, selected)
            if team_dir is None:
                raise
            filing_only = True
            save_json(run_dir / "filing_only.json", {
                "status": "filing only",
                "reason": "The analyst team did not finish. The report uses the saved SEC evidence.",
            })
            print("Continuing with a filing-only report.")
    worksheet_command=[sys.executable,str(WORKSHEET),str(team_dir),selected]
    if filing_only:
        worksheet_command.append("--filing-only")
    form10_evidence,form10_accession=saved_form10_evidence(selected,record)
    if spinoff_date:
        worksheet_command.extend(["--distribution-date", str(spinoff_date)])
    if form10_evidence:
        worksheet_command.extend(["--form10-evidence",str(form10_evidence),"--form10-accession",str(form10_accession)])
    if saved_team and not form10_evidence:
        from worksheet import apply_saved_market_data
        apply_saved_market_data(worksheet_data, team_dir)
        save_json(team_dir / "worksheet.json", worksheet_data)
        worksheet_path = team_dir / "worksheet.md"
    else:
        if saved_team:
            worksheet_command.append("--offline")
        worksheet_out=run_command("worksheet",worksheet_command,run_dir,env=env)
        match=re.search(r"(?m)^Worksheet: (.+)$",worksheet_out)
        if not match: raise DeskRunError("Worksheet completed without printing its saved path.")
        worksheet_path=Path(match.group(1).strip())
    if record and record.get("classification") == "spinoff":
        from equity_research_data import SecClient, read_sec_user_agent
        client = None
        if not saved_team:
            client = SecClient(read_sec_user_agent(ROOT), cache_dir=run_dir / "sec_cache")
        audit, sources = audit_arrangements(record, form10_evidence, run_dir, current_registry, ROOT, client)
        decision = build_decision(selected, read_json(team_dir / "worksheet.json"),
                                  read_json(team_dir / "manifest.json"), run_dir, audit, sources,
                                  read_json(cost_review, []) if cost_review else [])
        decision["trigger_review"] = compare_trigger(decision, prior_decision(run_dir, selected))
        hurdle = decision["hurdle_usd_millions"]
        if hurdle is not None:
            from decimal import Decimal
            decision["display_hurdle_usd_millions"] = f"{Decimal(hurdle):.1f}"
        save_json(run_dir / "decision_tracker.json", decision)
        (run_dir / "decision_tracker.md").write_text(format_decision(decision), encoding="utf-8")
    from desk_decision import decision_analysis, format_analysis_status
    analysis = decision_analysis(run_dir, team_dir, selected, spinoff=bool(record and record.get("classification") == "spinoff"))
    save_json(run_dir / "decision_analysis.json", analysis)
    (run_dir / "decision_analysis.md").write_text(format_analysis_status(analysis), encoding="utf-8")
    started=time.monotonic()
    final=finalize_outputs(run_dir,team_dir,worksheet_path,selected,record)
    print(f"Part hook_and_assembler: {time.monotonic()-started:.3f} seconds")
    (run_dir/"run_manifest.json").write_text(json.dumps({"ticker":selected,"screen":screen,"seeker_run":str(seeker_dir) if screen else None,"team_run":str(team_dir.relative_to(run_dir)),"worksheet":str(worksheet_path.relative_to(run_dir)),"registry_path":str(current_registry) if current_registry else None,"final_report":str(final),"report_format":"result-first"},indent=2)+"\n")
    print(f"Run folder: {run_dir}\nFinal report: {final}")
    return final

def replay(run_dir:Path) -> bool:
    """Reassemble from saved text only; no network client is called."""
    run_dir=run_dir.resolve(); manifest=json.loads((run_dir/"run_manifest.json").read_text(encoding="utf-8"))
    team_dir=run_dir / manifest["team_run"] if manifest.get("team_run") else None
    worksheet=run_dir / manifest["worksheet"] if manifest.get("worksheet") else None
    registry=read_json(run_dir / "selected_registry_record.json")
    if registry is None and not (run_dir / "factor_check_v2.json").is_file():
        registry=registry_row(manifest["ticker"],Path(manifest["registry_path"]) if manifest.get("registry_path") else None)
    expected=(run_dir/"final_report.md").read_bytes()
    actual=assemble_final(run_dir,team_dir,worksheet,manifest.get("ticker"),registry,
                          result_first=manifest.get("report_format") == "result-first").encode()
    target=run_dir/"replay"/"final_report.md"; target.parent.mkdir(parents=True,exist_ok=True); target.write_bytes(actual)
    passed=hashlib.sha256(expected).digest()==hashlib.sha256(actual).digest()
    report={"status":"PASS" if passed else "FAIL","network_calls":0,"networking":"disabled by file-only implementation","model_calls":0,"modeling":"disabled by file-only implementation","byte_identical":passed,"sha256_saved":hashlib.sha256(expected).hexdigest(),"sha256_replay":hashlib.sha256(actual).hexdigest()}
    (target.parent/"replay_proof.json").write_text(json.dumps(report,indent=2)+"\n")
    for name in ("decision_tracker.json", "screen_next_checks.json", "factor_check_v2.json", "hypothetical_scenario.json", "decision_analysis.json", "filing_only.json"):
        source = run_dir / name
        if source.is_file():
            shutil.copyfile(source, target.parent / name)
    print(f"Replay: {report['status']}; network calls: 0")
    return passed

def main(argv=None):
    p=argparse.ArgumentParser(); sub=p.add_subparsers(dest="command",required=True)
    run=sub.add_parser("run"); run.add_argument("ticker",help="A ticker or SCREEN")
    run.add_argument("--run-root",type=Path,default=ROOT/"runs"/"desk"); run.add_argument("--registry",type=Path,default=ROOT/"lab06_runs/SEEKER_2026-11-20_22-29-06-302032/registry.json")
    run.add_argument("--saved-team",type=Path,help="Use a saved verified team report and worksheet with no live calls.")
    run.add_argument("--saved-screen",action="store_true",help="Open the saved registry without picking or making live calls.")
    run.add_argument("--cost-review",type=Path,help="Reviewed separation evidence and comparable annual after-tax cost pairs.")
    rp=sub.add_parser("replay"); rp.add_argument("run_dir",type=Path)
    a=p.parse_args(argv)
    if a.command=="replay": return 0 if replay(a.run_dir) else 1
    try: run_desk(a.ticker,run_root=a.run_root,registry_path=a.registry,saved_team=a.saved_team,saved_screen=a.saved_screen,cost_review=a.cost_review)
    except Exception as exc:
        print(f"ERROR: {exc}",file=sys.stderr); return 1
    return 0
if __name__=="__main__": raise SystemExit(main())

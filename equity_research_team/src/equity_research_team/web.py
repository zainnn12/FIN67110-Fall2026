"""Loopback-only web page for the fixed equity-research team."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field, replace
from decimal import Decimal, InvalidOperation
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlparse

from equity_research_team.report_brief import RUN_FOLDER, build_brief, model_service_message, render_pdf
from equity_research_team.team_flow import PROJECT_DIR, WORKSPACE_DIR


STATIC_DIR = Path(__file__).resolve().parent / "static"
TICKER_RE = re.compile(r"^[A-Za-z][A-Za-z0-9.-]{0,9}$")
PACKAGE_SOURCE_DIR = PROJECT_DIR / "src"
ONE_DESK = WORKSPACE_DIR / "one_desk.py"
FALLBACK_BANNER = "Fallback evidence — not a successful live model-assisted report"
FALLBACK_RUNS = {
    "NVDA": WORKSPACE_DIR / "runs/lab09/DESK_2026-11-22_13-37-32-104848",
    "WMT": WORKSPACE_DIR / "runs/lab09/DESK_2026-11-22_13-37-44-279695",
}
PUBLISHED_REPORTS = {"CPRT_2026-12-01": "CPRT_LIVE_REPORT.md"}


@dataclass(frozen=True)
class RunInput:
    ticker: str
    peers: str = ""
    price: str = ""
    saved: bool = False
    registry: Path | None = None

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> "RunInput":
        ticker = str(payload.get("ticker", "")).strip().upper()
        if ticker != "SCREEN" and not TICKER_RE.fullmatch(ticker):
            raise ValueError("Use a valid U.S. ticker with at most 10 characters, or SCREEN.")

        peer_tokens = [
            item
            for item in re.split(r"[\s,]+", str(payload.get("peers", "")).strip())
            if item
        ]
        if len(peer_tokens) > 12:
            raise ValueError("Use at most 12 peers.")
        for token in peer_tokens:
            if not TICKER_RE.fullmatch(token):
                raise ValueError(f"Invalid peer ticker: {token}")
        peers = ",".join(token.upper() for token in peer_tokens)

        price_text = str(payload.get("price", "")).strip()
        if price_text:
            try:
                price = Decimal(price_text)
            except InvalidOperation as exc:
                raise ValueError("Price must be a number.") from exc
            if not price.is_finite() or price <= 0:
                raise ValueError("Price must be greater than 0.")
            price_text = str(price)
        return cls(ticker=ticker, peers=peers, price=price_text, saved=payload.get("saved") is True)


@dataclass
class RunRecord:
    run_id: str
    status: str = "queued"
    events: list[dict[str, Any]] = field(default_factory=list)
    report_path: str = ""
    report: str = ""
    run_dir: str = ""
    ticker: str = ""
    published: bool = False


_runs: dict[str, RunRecord] = {}
_lock = threading.Lock()


def build_command(run_input: RunInput) -> list[str]:
    command = [sys.executable, "-u", str(ONE_DESK), "run", run_input.ticker]
    if run_input.registry:
        command.extend(["--registry", str(run_input.registry)])
    if run_input.saved:
        if run_input.ticker == "SCREEN":
            command.append("--saved-screen")
        elif run_input.ticker in {"MSGR", "AAPL"}:
            variable = f"EQUITY_DESK_SAVED_{run_input.ticker}"
            path = os.environ.get(variable)
            if not path:
                raise ValueError(f"Set {variable} to the saved team folder before starting the page.")
            command.extend(["--saved-team", str(Path(path).resolve())])
        else:
            raise ValueError("Saved joined evidence is available for SCREEN and configured MSGR or AAPL runs.")
    return command


def build_environment(base_env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Set the package path and log encoding for the child process."""
    environment = dict(os.environ if base_env is None else base_env)
    environment["PYTHONIOENCODING"] = "utf-8"
    import_paths = [str(PACKAGE_SOURCE_DIR), str(WORKSPACE_DIR)]
    existing = environment.get("PYTHONPATH", "")
    if existing:
        import_paths.extend(existing.split(os.pathsep))
    environment["PYTHONPATH"] = os.pathsep.join(
        dict.fromkeys(path for path in import_paths if path)
    )
    return environment


def _save_ui_evidence(record: RunRecord, run_input: RunInput) -> None:
    if not record.run_dir:
        return
    run_dir = Path(record.run_dir)
    events = list(record.events)
    payload = {
        "source": "local UI subprocess event stream",
        "inputs": {
            "ticker": run_input.ticker,
            "peers": run_input.peers.split(",") if run_input.peers else [],
            "price": run_input.price or None,
            "saved": run_input.saved,
        },
        "status": record.status,
        "node_order": [
            item["name"] for item in events if item.get("kind") == "node"
        ],
        "report_path": record.report_path or None,
        "events": events,
    }
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "ui_evidence.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def _emit(record: RunRecord, kind: str, **payload: Any) -> None:
    with _lock:
        record.events.append({"kind": kind, **payload})


def _workspace_path(path: Path) -> str:
    """Return a stable workspace-relative path for saved evidence."""
    return path.resolve().relative_to(WORKSPACE_DIR.resolve()).as_posix()


def _load_saved_fallback(run_id: str, ticker: str) -> None:
    """Load a declared fallback package without a subprocess or external call."""
    record = _runs[run_id]
    run_dir = FALLBACK_RUNS.get(ticker)
    if run_dir is None:
        raise ValueError("Saved fallback evidence is available only for NVDA and WMT.")

    report_path = run_dir / "fallback_report.md"
    worksheet_path = run_dir / "fallback_worksheet.md"
    manifest_path = run_dir / "fallback_manifest.json"
    required = (report_path, worksheet_path, manifest_path, run_dir / "failure.json")
    missing_files = [path.name for path in required if not path.is_file()]
    if missing_files:
        raise FileNotFoundError(
            f"The saved fallback package is missing: {', '.join(missing_files)}"
        )

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    missing_outputs = list(manifest.get("not_produced", []))
    failure_reason = str(manifest["failure"]["reason"])
    report = report_path.read_text(encoding="utf-8")
    worksheet = worksheet_path.read_text(encoding="utf-8")

    record.run_dir = str(run_dir.resolve())
    record.report_path = _workspace_path(report_path)
    record.report = f"{report.rstrip()}\n\n---\n\n{worksheet}"
    record.ticker = ticker
    record.status = "fallback"
    brief = build_brief(run_dir, record.report, ticker, fallback=True)
    event = {
        "status": "fallback",
        "banner": FALLBACK_BANNER,
        "ticker": ticker,
        "saved_run": run_dir.name,
        "failure_reason": brief["failure"],
        "fallback_report_path": record.report_path,
        "fallback_worksheet_path": _workspace_path(worksheet_path),
        "fallback_manifest_path": _workspace_path(manifest_path),
        "missing_outputs": missing_outputs,
        "report": record.report,
        "brief": brief,
    }
    _emit(record, "fallback", **event)

    evidence = {
        "source": "local UI saved-fallback display path",
        "status": "fallback_displayed",
        "banner": FALLBACK_BANNER,
        "ticker": ticker,
        "saved_run": run_dir.name,
        "failure_reason": failure_reason,
        "fallback_report_path": record.report_path,
        "fallback_worksheet_path": event["fallback_worksheet_path"],
        "fallback_manifest_path": event["fallback_manifest_path"],
        "missing_outputs": missing_outputs,
        "network_calls": 0,
        "model_calls": 0,
        "live_joined_report_succeeded": False,
    }
    (run_dir / "fallback_ui_evidence.json").write_text(
        json.dumps(evidence, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def _run_team(run_id: str, run_input: RunInput) -> None:
    record = _runs[run_id]
    record.status = "running"
    _emit(record, "status", status="running")
    final_path: Path | None = None
    process_output: list[str] = []
    try:
        process = subprocess.Popen(
            build_command(run_input),
            cwd=PROJECT_DIR,
            env=build_environment(),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            bufsize=1,
        )
        assert process.stdout is not None
        for raw_line in process.stdout:
            line = raw_line.rstrip("\n")
            process_output.append(line)
            if line.startswith("Run folder: "):
                candidate_dir = Path(line.removeprefix("Run folder: ").strip())
                if not candidate_dir.is_absolute(): candidate_dir = WORKSPACE_DIR / candidate_dir
                record.run_dir = str(candidate_dir.resolve())
            if line.startswith("Node: "):
                _emit(record, "node", name=line.removeprefix("Node: "))
            elif line.startswith("Final report: "):
                candidate = Path(line.removeprefix("Final report: ").strip())
                if not candidate.is_absolute(): candidate = WORKSPACE_DIR / candidate
                final_path = candidate.resolve()
                record.report_path = str(final_path)
            _emit(record, "log", line=line)
        return_code = process.wait()
        if return_code != 0:
            exact_error = next((line for line in reversed(process_output) if line.startswith("ERROR:")), None)
            raise RuntimeError(exact_error or f"The joined desk stopped with exit code {return_code}.")
        if final_path is None or not final_path.is_file():
            raise RuntimeError("The run ended without a saved final report.")
        record.report = final_path.read_text(encoding="utf-8")
        run_dir = final_path.parent
        record.run_dir = str(run_dir)
        record.ticker = run_input.ticker
        manifest_path = run_dir / "run_manifest.json"
        if manifest_path.is_file():
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            record.ticker = manifest.get("ticker") or run_input.ticker
        display = tracker_display(run_dir)
        record.status = "complete"
        _emit(
            record,
            "complete",
            status="complete",
            report_path=record.report_path,
            report=record.report,
            brief=build_brief(run_dir, record.report, record.ticker),
            saved=run_input.saved,
            **display,
        )
        _save_ui_evidence(record, run_input)
    except Exception as exc:  # The exact process output is already in the event log.
        record.status = "failed"
        _emit(record, "error", status="failed", message=str(exc),
              display_message=model_service_message(str(exc)) or str(exc))
        _save_ui_evidence(record, run_input)


def tracker_display(run_dir: Path) -> dict:
    from one_desk import read_json

    tracker = read_json(run_dir / "decision_tracker.json")
    candidates = read_json(run_dir / "screen_next_checks.json", [])
    return {
        "tracker": tracker,
        "candidates": candidates,
        "scenario": read_json(run_dir / "hypothetical_scenario.json"),
    }


class PageHandler(BaseHTTPRequestHandler):
    server_version = "EquityResearchPage/1.0"

    def _send_bytes(
        self,
        body: bytes,
        *,
        status: HTTPStatus = HTTPStatus.OK,
        content_type: str = "application/json; charset=utf-8",
        attachment: str | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if attachment:
            self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
        self.end_headers()
        self.wfile.write(body)

    def _send_json(
        self, payload: Mapping[str, Any], status: HTTPStatus = HTTPStatus.OK
    ) -> None:
        self._send_bytes(
            json.dumps(payload, ensure_ascii=False).encode("utf-8"), status=status
        )

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        path = urlparse(self.path).path
        if path == "/":
            self._send_bytes(
                (STATIC_DIR / "index.html").read_bytes(),
                content_type="text/html; charset=utf-8",
            )
            return
        if path == "/health":
            self._send_json({"status": "ok"})
            return
        match = re.fullmatch(r"/api/runs/([a-f0-9]{32})/events", path)
        if match:
            self._stream_events(match.group(1))
            return
        match = re.fullmatch(r"/api/runs/([a-f0-9]{32})/report\.pdf", path)
        if match:
            self._download_pdf(match.group(1))
            return
        name = path.removeprefix("/api/reports/")
        if path.startswith("/api/reports/") and (name in PUBLISHED_REPORTS or re.fullmatch(RUN_FOLDER, name)):
            self._open_completed_report(name)
            return
        self._send_json({"detail": "Not found."}, HTTPStatus.NOT_FOUND)

    def _open_completed_report(self, name: str) -> None:
        published = name in PUBLISHED_REPORTS
        desk_root = (WORKSPACE_DIR / "runs" / ("live" if published else "desk")).resolve()
        folder = (desk_root / name).resolve()
        final = folder / PUBLISHED_REPORTS.get(name, "final_report.md")
        manifest = folder / ("manifest.json" if published else "run_manifest.json")
        if folder.parent != desk_root or final.resolve().parent != folder or not final.is_file() or not manifest.is_file():
            self._send_json({"detail": "Completed report not found."}, HTTPStatus.NOT_FOUND)
            return
        try:
            report = final.read_text(encoding="utf-8")
            metadata = json.loads(manifest.read_text(encoding="utf-8"))
            ticker = metadata.get("company", {}).get("ticker") if published else metadata.get("ticker")
            ticker = ticker or "SCREEN"
            display = tracker_display(folder)
            brief = build_brief(folder, report, ticker, published=published)
            ui = folder / "ui_evidence.json"
            ui_data = json.loads(ui.read_text(encoding="utf-8")) if ui.is_file() else {}
            log = "\n".join(str(event.get("line", "")) for event in ui_data.get("events", [])
                            if event.get("kind") == "log")
        except (OSError, ValueError, TypeError):
            self._send_json({"detail": "The saved report could not be read."}, HTTPStatus.BAD_REQUEST)
            return
        record = RunRecord(uuid.uuid4().hex, status="complete", report_path=str(final),
                           report=report, run_dir=str(folder), ticker=ticker, published=published)
        with _lock:
            _runs[record.run_id] = record
        self._send_json({"run_id": record.run_id, "report": report, "report_path": str(final),
                         "brief": brief, "log": log, "replay_available": not published, **display})

    def _download_pdf(self, run_id: str) -> None:
        with _lock:
            record = _runs.get(run_id)
        if not record or record.status not in {"complete", "fallback"}:
            self._send_json({"detail": "Completed report not found."}, HTTPStatus.NOT_FOUND)
            return
        try:
            folder = Path(record.run_dir)
            brief = build_brief(folder, record.report, record.ticker,
                                fallback=record.status == "fallback", published=record.published)
            brief["candidates"] = tracker_display(folder)["candidates"]
            content = render_pdf(brief)
        except (OSError, ValueError, TypeError):
            self._send_json({"detail": "The PDF could not be generated from this report."}, HTTPStatus.BAD_REQUEST)
            return
        ticker = re.sub(r"[^A-Z0-9.-]", "", record.ticker.upper()) or "desk"
        self._send_bytes(content, content_type="application/pdf", attachment=f"{ticker}-research-report.pdf")

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        path = urlparse(self.path).path
        action = re.fullmatch(r"/api/runs/([a-f0-9]{32})/(scenario|replay)", path)
        if action:
            self._tracker_action(*action.groups())
            return
        if path not in {"/api/runs", "/api/fallbacks"}:
            self._send_json({"detail": "Not found."}, HTTPStatus.NOT_FOUND)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 1 or length > 16_384:
                raise ValueError("The request body has an invalid size.")
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, Mapping):
                raise ValueError("The request body must be a JSON object.")
            run_input = RunInput.from_payload(payload)
            screen_id = payload.get("screen_run_id")
            if screen_id:
                from one_desk import read_json
                with _lock:
                    screen_run = _runs.get(str(screen_id))
                if screen_run is None or screen_run.status != "complete":
                    raise ValueError("Open a completed screen before researching its candidates.")
                folder = Path(screen_run.run_dir)
                candidates = read_json(folder / "screen_next_checks.json", [])
                if not any(row["ticker"] == run_input.ticker for row in candidates):
                    raise ValueError("The ticker is absent from this screen.")
                manifest = read_json(folder / "run_manifest.json")
                run_input = replace(run_input, registry=Path(manifest["registry_path"]))
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"detail": str(exc)}, HTTPStatus.BAD_REQUEST)
            return

        run_id = uuid.uuid4().hex
        record = RunRecord(run_id=run_id)
        with _lock:
            _runs[run_id] = record
        if path == "/api/fallbacks":
            try:
                _load_saved_fallback(run_id, run_input.ticker)
            except (ValueError, FileNotFoundError, KeyError, json.JSONDecodeError) as exc:
                with _lock:
                    _runs.pop(run_id, None)
                self._send_json({"detail": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            self._send_json(
                {"run_id": run_id, "status": "fallback"}, HTTPStatus.ACCEPTED
            )
            return
        threading.Thread(
            target=_run_team,
            args=(run_id, run_input),
            name=f"equity-run-{run_id[:8]}",
            daemon=True,
        ).start()
        self._send_json(
            {"run_id": run_id, "status": "queued"}, HTTPStatus.ACCEPTED
        )

    def _tracker_action(self, run_id: str, action: str) -> None:
        from one_desk import replay
        from spinoff_tracker import scenario, save_json

        with _lock:
            record = _runs.get(run_id)
            if record is None or record.status != "complete" or record.published:
                self._send_json({"detail": "Completed run not found."}, HTTPStatus.NOT_FOUND)
                return
            run_dir = Path(record.run_dir)
        try:
            if action == "replay":
                if not replay(run_dir):
                    raise ValueError("Offline replay differs from the saved report.")
                self._send_json({"report": (run_dir / "replay" / "final_report.md").read_text(encoding="utf-8"),
                                 **tracker_display(run_dir / "replay")})
                return
            length = int(self.headers.get("Content-Length", "0"))
            if not 1 <= length <= 1024:
                raise ValueError("The scenario request has an invalid size.")
            payload = json.loads(self.rfile.read(length))
            decision = tracker_display(run_dir)["tracker"]
            if decision is None or not isinstance(payload, dict):
                raise ValueError("The scenario requires a decision tracker.")
            result = scenario(decision, payload.get("increment"))
            with _lock:
                temporary = run_dir / ".hypothetical_scenario.tmp"
                save_json(temporary, result)
                temporary.replace(run_dir / "hypothetical_scenario.json")
            self._send_json(result)
        except (OSError, ValueError, ArithmeticError) as exc:
            self._send_json({"detail": str(exc)}, HTTPStatus.BAD_REQUEST)

    def _stream_events(self, run_id: str) -> None:
        with _lock:
            exists = run_id in _runs
        if not exists:
            self._send_json({"detail": "Run not found."}, HTTPStatus.NOT_FOUND)
            return

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        cursor = 0
        try:
            while True:
                with _lock:
                    record = _runs[run_id]
                    pending = list(record.events[cursor:])
                    status = record.status
                for event in pending:
                    cursor += 1
                    data = json.dumps(event, ensure_ascii=False)
                    self.wfile.write(f"data: {data}\n\n".encode("utf-8"))
                if not pending:
                    self.wfile.write(b": keepalive\n\n")
                self.wfile.flush()
                if status in {"complete", "failed", "fallback"} and cursor >= len(record.events):
                    return
                time.sleep(0.35)
        except (BrokenPipeError, ConnectionResetError):
            return

    def log_message(self, format: str, *args: Any) -> None:
        print(f"Page: {self.address_string()} - {format % args}")


def make_server(host: str = "127.0.0.1", port: int = 8000) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), PageHandler)


def main() -> None:
    port = int(os.environ.get("EQUITY_RESEARCH_PAGE_PORT", "8000"))
    server = make_server(port=port)
    actual_port = server.server_address[1]
    print(f"Agent team page: http://127.0.0.1:{actual_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

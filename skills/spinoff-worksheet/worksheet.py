#!/usr/bin/env python3
"""Deterministic owner-cash-flow worksheet for a saved team run."""
from __future__ import annotations
import argparse, json, os, re, sys
from collections.abc import Mapping
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEAM = ROOT / "equity_research_team"
sys.path.insert(0, str(TEAM / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "skills" / "spinoff-seeker" / "scripts"))
from dotenv import dotenv_values
from research_roles import build_role_client, number_document_lines
from spinoff_worksheet_hook import validate_report
from closes_reader import CloseReaderError, FinancialDatasetsClosesReader

CONFIG = json.loads((Path(__file__).parent / "worksheet_config.json").read_text(encoding="utf-8"))
PERSONA = (Path(__file__).parent / "investor_persona.md").read_text(encoding="utf-8")
Q = Decimal("0.01")
FORM10_EXTRACTION_SPECS = {
    "0001193125-26-409182": {
        "form": "10-12B/A", "period": ("2025-07-01", "2026-06-30"),
        "headings": {1769: "For the Year Ended June 30, 2026",
                     1770: "in thousands, except per share data", 5088: "Years Ended June 30"},
        "lines": {
            "net_income": (1791, "Net (loss) income and comprehensive (loss) income", -1, "Pro forma net loss", "USD"),
            "depreciation_and_amortization": (1781, "Depreciation and amortization", -1, "Pro forma depreciation and amortization", "USD"),
            "property_additions": (5108, "Capital expenditures", 0, "Historical capital expenditures for the matching fiscal year", "USD"),
            "diluted_shares": (1797, "Diluted", -1, "Pro forma diluted weighted-average shares", "shares"),
        },
    },
    "0001193125-26-241891": {
        "form": "10-12B/A", "period": ("2024-12-29", "2026-01-03"),
        "headings": {2282: "FOR THE FISCAL YEAR ENDED JANUARY 3, 2026",
                     2283: "in thousands, except per share amounts", 2284: "Autonomous Entity Adjustments | Pro Forma",
                     2299: "Weighted average common shares outstanding",
                     4516: "FOR THE FISCAL YEARS ENDED JANUARY 3, 2026", 4517: "amounts in thousands"},
        "lines": {
            "net_income": (2295, "Net earnings", -1, "Pro forma annual net earnings", "USD"),
            "depreciation_and_amortization": (4522, "Depreciation and amortization", 0, "Historical depreciation and amortization for the matching fiscal year", "USD"),
            "property_additions": (4536, "Additions to property, plant and equipment", 0, "Historical capital expenditures for the matching fiscal year", "USD"),
            "diluted_shares": (2301, "Diluted", -1, "Pro forma diluted weighted-average shares", "shares"),
        },
    },
    "0001628280-26-041399": {
        "form": "10-12B/A", "period": ("2025-01-01", "2025-12-31"), "scale": 1_000_000,
        "headings": {
            1014: "For the Year Ended December 31, 2025 (in millions, except per share amounts)",
            1035: "common shares outstanding",
            3415: "COMBINED STATEMENTS OF CASH FLOWS",
            3416: "Dollars in millions", 3417: "Years Ended December 31", 3418: "2025 | 2024 | 2023",
        },
        "lines": {
            "net_income": (1031, "Net income attributable to Aerospace", -1, "Pro forma annual net income attributable to Aerospace", "USD"),
            "depreciation_and_amortization": ((3422, 3423), ("Depreciation", "Amortization"), 0,
                                            "Historical depreciation and amortization for the matching fiscal year", "USD"),
            "property_additions": (3437, "Capital expenditures", 0, "Historical capital expenditures for the matching fiscal year", "USD"),
            "diluted_shares": (1037, "Diluted", -1, "Pro forma diluted weighted-average shares", "shares"),
        },
    },
}

def low_case_equity(cash_flow, assumptions=None):
    case = assumptions if assumptions is not None else CONFIG["low_case"]
    haircut, growth, required = (Decimal(case[key]) for key in ("haircut", "growth_rate", "required_return"))
    if not all(value.is_finite() for value in (haircut, growth, required)):
        raise ValueError("Low-case assumptions must be finite.")
    if not 0 <= haircut < 1 or not required > max(growth, 0):
        raise ValueError("Require a haircut from 0 to less than 1 and a positive return above growth.")
    return max(Decimal(0), cash_flow * (1 - haircut)) / (required - growth)

def money(value): return Decimal(str(value)).quantize(Q, rounding=ROUND_HALF_UP)
def decimal_text(value): return format(Decimal(value),"f")
def fact_value(facts, key):
    item = facts.get(key) or {}; current = item.get("current") or {}
    if current.get("val") is None: return None, item, current
    return Decimal(str(current["val"])), item, current

def _table_numbers(line: str) -> list[Decimal]:
    """Read signed table values from saved SEC text without using prose numbers."""
    values=[]
    pattern=re.compile(r"\(\s*([\d,]+(?:\.\d+)?)\s*\|?\s*\)|(?<![A-Za-z0-9])([\d,]+(?:\.\d+)?)(?![A-Za-z0-9])")
    for match in pattern.finditer(line):
        negative=match.group(1) is not None
        raw=match.group(1) or match.group(2)
        value=Decimal(raw.replace(",",""))
        values.append(-value if negative else value)
    return values

def parse_form10_comparable_annual_pro_forma(path: Path, *, accession: str | None = None):
    """Extract a reviewed comparable annual Form 10 basis from saved text.

    The parser fails closed if the annual header, units, labels, line locations, or
    accession filename do not match the saved evidence. It never reads a 10-Q.
    """
    path=Path(path).resolve()
    if not path.is_file(): raise ValueError(f"Missing saved Form 10 evidence: {path}")
    match=re.fullmatch(r"Form10_(\d{10}-\d{2}-\d{6})_information\.txt",path.name)
    if not match: raise ValueError("Form 10 evidence filename must contain its accession.")
    saved_accession=match.group(1)
    if accession is not None and saved_accession != accession:
        raise ValueError(f"Form 10 accession mismatch: expected {accession}, found {saved_accession}")
    extraction=FORM10_EXTRACTION_SPECS.get(saved_accession)
    if extraction is None:
        raise ValueError(f"No verified Form 10 extraction map exists for accession {saved_accession}.")
    lines=path.read_text(encoding="utf-8", errors="strict").splitlines()
    def saved_line(number:int, label:str) -> str:
        if number > len(lines): raise ValueError(f"Saved Form 10 has no line {number}.")
        line=lines[number-1]
        if label not in line: raise ValueError(f"Saved Form 10 line {number} does not contain {label!r}.")
        return line
    for line_no, heading in extraction["headings"].items():
        saved_line(line_no, heading)
    start, end = extraction["period"]
    try: source_path=str(path.relative_to(ROOT))
    except ValueError: source_path=str(path)
    scale = extraction.get("scale", 1_000)
    scale_name = "millions" if scale == 1_000_000 else "thousands"
    facts = {}
    for key, (line_no, label, position, description, unit) in extraction["lines"].items():
        numbers = (line_no,) if isinstance(line_no, int) else line_no
        labels = (label,) if isinstance(label, str) else label
        quotes = [saved_line(number, expected) for number, expected in zip(numbers, labels, strict=True)]
        values = [_table_numbers(quote) for quote in quotes]
        if any(not -len(row) <= position < len(row) for row in values):
            raise ValueError(f"A Form 10 table value is missing for {description}.")
        value = int(sum(row[position] for row in values) * scale)
        source_unit = f"USD {scale_name}" if unit == "USD" else f"shares in {scale_name}"
        facts[key] = {
            "label": description, "taxonomy": "Form 10 information statement", "tag": description,
            "unit": unit, "source_unit": source_unit, "source_path": source_path,
            "source_line": numbers[0], "source_lines": list(numbers), "source_quote": "\n".join(quotes),
            "current": {
                "val": value, "start": start, "end": end, "accn": saved_accession, "form": extraction["form"],
                "source_line": numbers[0], "source_path": source_path, "source_unit": source_unit,
            },
        }
    return {"facts": facts, "accession": saved_accession, "form": extraction["form"],
            "period_start": start, "period_end": end,
            "source_path": source_path, "source_units": f"USD {scale_name}, except shares in {scale_name}"}


def aligned_owner_cash_flow(data):
    required=("net_income","depreciation_and_amortization","property_additions","diluted_shares")
    candidates=[]
    ttm=data.get("reported_after_spin_ttm")
    if isinstance(ttm,Mapping): candidates.append(("reported-after-spin trailing-twelve-month",ttm.get("facts",ttm)))
    if data.get("worksheet_basis")=="reported-after-spin trailing-twelve-month":
        candidates.append(("reported-after-spin trailing-twelve-month",data.get("worksheet_facts",data.get("facts",{}))))
    proforma=data.get("form10_comparable_annual_pro_forma")
    if isinstance(proforma,Mapping): candidates.append(("Form 10 comparable annual pro-forma",proforma.get("facts",proforma)))
    if data.get("worksheet_basis")=="Form 10 comparable annual pro-forma":
        candidates.append(("Form 10 comparable annual pro-forma",data.get("worksheet_facts",data.get("facts",{}))))
    if not candidates:
        return None, {}, "not computed: neither reported-after-spin TTM nor comparable annual Form 10 pro-forma inputs are identified"
    errors=[]
    for basis,facts in candidates:
        vals={key:fact_value(facts,key) for key in required}
        if any(v[0] is None for v in vals.values()):
            errors.append(f"{basis} has missing required figures");continue
        points=[v[2] for v in vals.values()]
        starts={p.get("start") for p in points}; ends={p.get("end") for p in points}; accs={p.get("accn") for p in points}
        if len(starts)!=1 or len(ends)!=1 or len(accs)!=1 or None in starts or None in ends or None in accs:
            errors.append(f"{basis} figures do not share one cited filing and matched start/end dates");continue
        start=next(iter(starts));end=next(iter(ends))
        from datetime import date
        try: duration=(date.fromisoformat(end)-date.fromisoformat(start)).days
        except (TypeError,ValueError): duration=0
        if not 360 <= duration <= 370:
            errors.append(f"{basis} is not a full comparable annual or trailing-twelve-month period");continue
        income,da,capex,shares=[vals[k][0] for k in required]
        base_usd=income+da-abs(capex)
        return base_usd,vals,f"aligned {basis} figures"
    return None, vals, "not computed: "+"; ".join(errors)

def source_texts(run_dir):
    return [p.read_text(encoding="utf-8", errors="replace") for p in run_dir.glob("*.txt") if p.is_file()]

def assemble(run_dir: Path, ticker: str, *, form10_evidence: Path | None = None, form10_accession: str | None = None, distribution_date: str | None = None):
    facts_path = run_dir / "facts.json"
    if not facts_path.is_file(): raise ValueError(f"Missing saved facts.json in {run_dir}")
    data = json.loads(facts_path.read_text(encoding="utf-8"))
    if distribution_date and not data.get("reported_after_spin_ttm") and not data.get("worksheet_basis"):
        saved_annual = data.get("annual_valuation_facts") or data.get("facts", {})
        earnings = (saved_annual.get("net_income") or {}).get("current") or {}
        start = earnings.get("start")
        if start and date.fromisoformat(start) > date.fromisoformat(distribution_date):
            # The existing matcher still requires a full year and one filing for all inputs.
            data["reported_after_spin_ttm"] = saved_annual
    parsed_form10=None
    if form10_evidence is not None:
        parsed_form10=parse_form10_comparable_annual_pro_forma(form10_evidence,accession=form10_accession)
        data=dict(data)
        data["form10_comparable_annual_pro_forma"]=parsed_form10
    base_usd, vals, basis = aligned_owner_cash_flow(data)
    if not vals:
        vals = {key: (None, {}, {}) for key in ("net_income", "depreciation_and_amortization", "property_additions", "diluted_shares")}
    if vals["diluted_shares"][0] is None:
        vals["diluted_shares"] = fact_value(data.get("facts", {}), "diluted_shares")
    shares = vals["diluted_shares"][0]
    price = None
    candidates = []
    for text in source_texts(run_dir):
        for match in re.finditer(r"(?m)^.*(?:last eligible close|regular close|close price).*?(\$?\d[\d,]*\.\d{1,6}).*$", text, re.I):
            try: candidates.append(Decimal(match.group(1).replace("$", "").replace(",", "")))
            except InvalidOperation: pass
    # Price is accepted only from deterministic saved close evidence, not the agent prose.
    px_file = run_dir / "worksheet_closes.json"
    if px_file.is_file():
        close_rows = json.loads(px_file.read_text(encoding="utf-8")).get("closes", [])
        eligible = sorted((r for r in close_rows if r.get("date") and r.get("close")), key=lambda r:r["date"])
        if eligible: price = Decimal(str(eligible[-1]["close"]))
    result = {"ticker": ticker.upper(), "run_dir": str(run_dir), "source_basis": basis,
              "base_owner_cash_flow_usd_millions": None, "period": None, "diluted_shares_millions": None,
              "last_eligible_close_usd": str(price) if price is not None else None,
              "low_value_per_share_usd": None, "mid_value_per_share_usd": None,
              "median_daily_dollar_volume_usd": None, "purchase_size_percent": None,
              "view": "Not computed", "conviction": "Not computed", "inputs": {}, "source_evidence": []}
    if parsed_form10:
        result["source_evidence"].append(parsed_form10["source_path"])
        result["correction_note"]="The valuation uses one annual Form 10 period. Historical cash-flow inputs are identified alongside the pro forma figures in the input citations."
    for key, (value, item, point) in vals.items():
        result["inputs"][key] = {"value": str(value) if value is not None else None, "tag": item.get("tag"), "unit":item.get("unit"), "source_unit":item.get("source_unit"), "period_start": point.get("start"), "period_end": point.get("end"), "accession": point.get("accn"), "form": point.get("form"), "source_path":item.get("source_path") or point.get("source_path"), "source_line":item.get("source_line") or point.get("source_line"), "source_lines":item.get("source_lines"), "source_quote":item.get("source_quote")}
    if base_usd is not None and shares is not None and shares > 0:
        base_m = base_usd / Decimal(1_000_000)
        shares_m = shares / Decimal(1_000_000)
        income=vals["net_income"][0]; da=vals["depreciation_and_amortization"][0]; capex=vals["property_additions"][0]
        low_eq = low_case_equity(base_m)
        mid_eq = max(Decimal(0), base_m) * Decimal("1.02") / (Decimal("0.10") - Decimal("0.02"))
        result.update({"base_owner_cash_flow_usd_millions": decimal_text(base_m), "owner_cash_flow_calculation_usd_millions":f"{decimal_text(income/Decimal(1_000_000))} + {decimal_text(da/Decimal(1_000_000))} - {decimal_text(abs(capex)/Decimal(1_000_000))} = {decimal_text(base_m)}", "period": vals["net_income"][2].get("start")+" to "+vals["net_income"][2].get("end"), "diluted_shares_millions": decimal_text(shares_m), "low_equity_value_usd_millions": decimal_text(low_eq), "mid_equity_value_usd_millions": decimal_text(mid_eq), "low_value_per_share_usd":decimal_text(low_eq/shares_m), "mid_value_per_share_usd":decimal_text(mid_eq/shares_m)})
        if price is not None:
            result["view"] = "Price is at or below low-case value" if price <= low_eq / shares_m else "Price is above low-case value"
            result["conviction"] = "Low"
        else:
            result["view"] = "Not computed: price unavailable"
    return result

PERSONA_SCHEMA = {
    "type": "object",
    "properties": {"analysis": {"type": "string"}, "insight_line": {"type": "integer"}},
    "required": ["analysis", "insight_line"],
    "additionalProperties": False,
}
RELEASE_FIGURE = re.compile(r"\$\s*\d[\d,.]*|\b\d[\d,.]*\s+(?:percent|million|billion)\b", re.I)

def persona_call(result, run_dir, client=None):
    verified_path=run_dir/"verified_report.md"
    if not verified_path.is_file(): raise ValueError("A saved verified team report is required for the persona call.")
    release_paths = sorted(
        path for prefix in ("8-K_EX-99.1_", "8-K_EX-99_")
        for path in run_dir.glob(f"{prefix}*.txt")
    )
    release_path = release_paths[0] if release_paths else None
    release = release_path.read_text(encoding="utf-8", errors="replace") if release_path else ""
    accession = release_path.stem.rsplit("_", 1)[-1] if release_path else None
    if accession:
        accession = re.sub(r"^(\d{10})(\d{2})(\d{6})$", r"\1-\2-\3", accession)
    release_lines = release.splitlines()
    opening_lines = [(i, line) for i, line in enumerate(release_lines, 1) if line.strip()][:18]
    first_paragraph = " ".join(line.strip() for _, line in opening_lines)
    opening_end = opening_lines[-1][0] if opening_lines else 0
    opening_figures = set(RELEASE_FIGURE.findall(first_paragraph))
    insight_candidates = {
        number: line.strip()
        for number, line in enumerate(release_lines, 1)
        if accession and number > opening_end and line.rstrip().endswith(".")
        and set(RELEASE_FIGURE.findall(line)) - opening_figures
    }
    evidence = {
        "verified_team_report": verified_path.read_text(encoding="utf-8"),
        "worksheet_computations": result,
        "saved_filing_facts": json.loads((run_dir / "facts.json").read_text(encoding="utf-8")),
        "earnings_release_opening_paragraph_candidate": first_paragraph,
        "earnings_release_accession": accession,
        "saved_earnings_release": number_document_lines(release),
    }
    instructions = (
        PERSONA + "\n\nUse only the saved evidence. The worksheet prints the scores and arithmetic. "
        "Keep the analysis qualitative. Explain which worksheet inputs support or limit the view "
        "without writing numbers in the analysis. Do not carry forward values marked wrong or "
        "unsupported in the verification table. Do not calculate, convert units, or round. "
        "For the Insight, select the most material line from the supplied candidate lines. "
        "Prefer a sentence that states its period and units. The worksheet will quote the selected "
        "line verbatim and cite it. Return 0 when the candidate list is empty."
    )
    request = {
        "task": "Apply the investor persona to the saved evidence.",
        "context": evidence,
        "expected_output": {
            "analysis": "A short qualitative explanation of the worksheet's view or its limits.",
            "insight_line": "The saved earnings release line to quote, or 0 if unavailable.",
        },
    }
    evidence["insight_candidate_lines"] = list(insight_candidates)
    schema = {
        **PERSONA_SCHEMA,
        "properties": {
            **PERSONA_SCHEMA["properties"],
            "insight_line": {"type": "integer", "enum": list(insight_candidates) or [0]},
        },
    }
    (run_dir/"persona_model_input.json").write_text(json.dumps({"role":"Investor Persona","instructions":instructions,"request":request,"schema_name":"spinoff_persona","output_schema":schema},indent=2)+"\n")
    if client is None:
        client = build_role_client(ROOT)
        print(f"Worksheet model provider: {client.provider} ({client.model})")
    output = client.call(
        role="Investor Persona", instructions=instructions, request=request,
        schema_name="spinoff_persona", output_schema=schema,
    )
    (run_dir / "persona_model_output.json").write_text(json.dumps(output, indent=2) + "\n")

    analysis = str(output.get("analysis", "")).strip()
    view = result.get("view", "Not computed")
    if view.startswith("Not computed"):
        analysis = "The available worksheet inputs do not establish a valuation view."
    elif not analysis or re.search(r"\d", analysis):
        analysis = f"The worksheet records a {view} view. The supporting inputs are listed below."
    insight = "No additional filing-supported insight was selected."
    line_number = output.get("insight_line")
    if isinstance(line_number, int) and line_number in insight_candidates:
        quote = insight_candidates[line_number]
        insight = f'“{quote}” [earnings release accession {accession}, saved-text line {line_number}].'
    return {"analysis": analysis, "insight": insight}

def offline_persona(result, run_dir):
    """Create correction prose from deterministic results and a saved insight only."""
    saved_path=run_dir/"persona_model_call.json"
    saved=json.loads(saved_path.read_text(encoding="utf-8")) if saved_path.is_file() else {}
    if result.get("base_owner_cash_flow_usd_millions") is None:
        analysis = "A comparable cash-flow basis is needed to estimate a value."
    elif result.get("last_eligible_close_usd") is None:
        analysis = "The worksheet estimates value from the cited annual inputs. A dated close is needed for the price comparison."
    else:
        analysis = f"The worksheet compares the closing price with the low case. {result['view']}."
    return {"analysis": analysis, "insight": saved.get("insight", "No additional filing-supported insight was selected.")}


def apply_saved_market_data(result, run_dir):
    """Load only an existing close file; never call a market-data client."""
    path=run_dir/"worksheet_closes.json"
    if not path.is_file(): raise ValueError("Offline regeneration requires saved worksheet_closes.json.")
    rows=json.loads(path.read_text(encoding="utf-8")).get("closes",[])
    eligible=sorted((row for row in rows if row.get("date") and row.get("close")),key=lambda row:row["date"])
    if eligible:
        result["last_eligible_close_usd"]=str(eligible[-1]["close"])
        result["price_date"]=eligible[-1]["date"]
        result["volume_start_date"]=eligible[0]["date"]
        result["volume_end_date"]=eligible[-1]["date"]
    return eligible

def save_market_data(result, run_dir, api_key=None, reader=None):
    if reader is None:
        from dotenv import dotenv_values
        api_key=api_key or dotenv_values(ROOT/".env").get("FINANCIAL_DATASETS_API_KEY")
        reader=FinancialDatasetsClosesReader(api_key)
    end=date.today(); start=end-timedelta(days=120)
    closes=reader.daily_closes(result["ticker"],start,end)
    payload_rows=[]
    for payload in reader.last_payloads:
        for row in payload.get("prices",[]) if isinstance(payload,dict) else []:
            if isinstance(row,dict): payload_rows.append(row)
    close_rows=[]
    for item in closes:
        row=next((r for r in payload_rows if str(r.get("time",""))[:10]==item.trading_date.isoformat()),{})
        close_rows.append({"date":item.trading_date.isoformat(),"close":str(item.close),"volume":str(row.get("volume")) if row.get("volume") is not None else None,"source":item.source})
    (run_dir/"worksheet_closes.json").write_text(json.dumps({"ticker":result["ticker"],"source":"financialdatasets.ai","closes":close_rows},indent=2)+"\n")
    if close_rows:
        result["last_eligible_close_usd"]=close_rows[-1]["close"]
        result["price_date"]=close_rows[-1]["date"]
        result["volume_start_date"]=close_rows[0]["date"]
        result["volume_end_date"]=close_rows[-1]["date"]
    return close_rows

def score_persona_criteria(result,run_dir,data):
    price=Decimal(result["last_eligible_close_usd"]) if result.get("last_eligible_close_usd") else None
    low=Decimal(result["low_value_per_share_usd"]) if result.get("low_value_per_share_usd") else None
    if price is not None and low is not None:
        margin_score=2 if price<=low*Decimal("0.80") else (1 if price<=low else 0)
        margin={"score":margin_score,"basis":"price compared with low-case value per share","number":str(price),"filing_tag":"saved daily close and deterministic low-case worksheet computation","period":result.get("price_date","not known"),"calculation":f"price {price} compared with 80% of low case {decimal_text(low*Decimal('0.80'))} and low case {decimal_text(low)}"}
    else:
        margin={"score":0,"basis":"not computed: price-to-low-case comparison unavailable","number":"not known","filing_tag":"not known","period":"not known","calculation":"not computed"}
    periods=data.get("owner_cash_flow_periods",[])
    if isinstance(periods,list) and periods:
        valid=[x for x in periods if x.get("value") is not None and x.get("period") and x.get("tag")]
        positive=[x for x in valid if Decimal(str(x["value"]))>0]
        owner_score=min(2,len(positive))
        owner={"score":owner_score,"basis":"positive valid owner-cash-flow periods only","number":"; ".join(str(x["value"]) for x in valid) or "not known","filing_tag":"; ".join(str(x["tag"]) for x in valid) or "not known","period":"; ".join(str(x["period"]) for x in valid) or "not known","calculation":f"{len(positive)} positive values among {len(valid)} valid cited periods"}
    elif result.get("base_owner_cash_flow_usd_millions") is not None:
        value=Decimal(result["base_owner_cash_flow_usd_millions"]); owner_score=1 if value>0 else 0
        owner_input=result.get("inputs",{}).get("net_income",{})
        owner={"score":owner_score,"basis":"one valid base owner-cash-flow period; second comparable period not established","number":str(value),"filing_tag":f"{owner_input.get('form','saved filing')} accession {owner_input.get('accession','not known')}","period":result.get("period","not known"),"calculation":"one positive valid period" if value>0 else "one nonpositive valid period"}
    else:
        owner={"score":0,"basis":"not known: valid comparable cash-flow periods are unavailable","number":"not known","filing_tag":"not known","period":"not known","calculation":"not computed"}
    burden=data.get("parent_burden") or {}; burden_status=burden.get("status")
    if burden_status=="no_material_obligations" and burden.get("source") and burden.get("section"):
        parent={"score":2,"basis":"filing states no material inherited debt or restrictions","number":burden.get("amount","none stated"),"filing_tag":burden.get("source"),"period":burden.get("period","not known"),"calculation":burden.get("section")}
    elif burden_status=="obligations_stated_manageable" and burden.get("amount") is not None and burden.get("owner_cash_flow") is not None and burden.get("source") and burden.get("calculation"):
        parent={"score":1,"basis":"supported obligations shown manageable relative to owner cash flow","number":str(burden["amount"]),"filing_tag":burden["source"],"period":burden.get("period","not known"),"calculation":burden["calculation"]}
    else:
        parent={"score":0,"basis":"not known: inherited obligations or restrictions are not established","number":"not known","filing_tag":"not known","period":"not known","calculation":"not computed"}
    purchases=data.get("insider_purchases",[]); distinct={str(x.get("insider_id")) for x in purchases if x.get("qualifying") is True and x.get("insider_id") and x.get("source") and x.get("period")}
    if data.get("insider_data_complete") is True:
        insider_score=2 if len(distinct)>=2 else (1 if len(distinct)==1 else 0)
        insider={"score":insider_score,"basis":"distinct qualifying Form 4 code-P purchasers","number":str(len(distinct)),"filing_tag":"; ".join(sorted({str(x.get('source')) for x in purchases if x.get('qualifying') is True and x.get('source')})) or "Form 4 code-P search complete; none qualifying","period":"first 30 days after distribution","calculation":f"{len(distinct)} distinct qualifying insiders"}
    else:
        insider={"score":0,"basis":"not known: complete first-30-day Form 4 review is unavailable","number":"not known","filing_tag":"not known","period":"not known","calculation":"not computed"}
    pct=Decimal(result["purchase_size_percent"]) if result.get("purchase_size_percent") is not None else None
    liquidity_score=2 if pct is not None and pct<=Decimal("0.5") else (1 if pct is not None and pct<=Decimal("1") else 0)
    liquidity={"score":liquidity_score,"basis":"median daily dollar volume compared with client purchase","number":result.get("median_daily_dollar_volume_usd") or "not known","filing_tag":"Financial Datasets daily close and volume" if pct is not None else "not known","period":f"{result.get('volume_start_date','not known')} to {result.get('volume_end_date','not known')}","calculation":f"{CONFIG['client_purchase_usd']} / {result.get('median_daily_dollar_volume_usd') or 'not known'} × 100 = {result.get('purchase_size_percent') or 'not known'}%"}
    result["criterion_scores"]={"margin_of_safety":margin,"owner_cash_flow":owner,"parent_burden":parent,"insider_alignment":insider,"liquidity":liquidity}
    return result

def calculate_liquidity(result, run_dir):
    close_path = run_dir / "worksheet_closes.json"
    close_rows = json.loads(close_path.read_text(encoding="utf-8")).get("closes", []) if close_path.is_file() else []
    if close_rows:
        dollar_volumes=[]
        for row in close_rows:
            if row["volume"] is not None:
                dollar_volumes.append(Decimal(row["volume"])*Decimal(row["close"]))
        if dollar_volumes:
            ordered=sorted(dollar_volumes); mid=len(ordered)//2
            median=ordered[mid] if len(ordered)%2 else (ordered[mid-1]+ordered[mid])/2
            result["median_daily_dollar_volume_usd"]=str(median)
            share_percent = Decimal(CONFIG["client_purchase_usd"]) / median * 100 if median else None
            result["purchase_size_percent"] = str(share_percent) if share_percent is not None else None
            if share_percent is not None:
                result["liquidity_display"] = {
                    "median_usd": f"{money(median):,}",
                    "purchase_percent": (
                        "<0.0001%" if 0 < share_percent < Decimal("0.0001")
                        else f"{share_percent.quantize(Decimal('0.0001'), rounding=ROUND_HALF_UP):f}".rstrip("0").rstrip(".") + "%"
                    ),
                }
    if result["base_owner_cash_flow_usd_millions"] is not None and result["diluted_shares_millions"] and result["last_eligible_close_usd"]:
        low=Decimal(result.get("low_equity_value_usd_millions",0))/Decimal(result["diluted_shares_millions"])
        result["low_value_per_share_usd"]=decimal_text(low)
        price=Decimal(result["last_eligible_close_usd"])
        result["view"]="Price is at or below low-case value" if price<=low else "Price is above low-case value"
        data=json.loads((run_dir/"facts.json").read_text(encoding="utf-8")) if (run_dir/"facts.json").exists() else {}
        score_persona_criteria(result,run_dir,data)
        scores=result.get("criterion_scores",{})
        known_all=all(item.get("number") not in (None,"not known") for item in scores.values())
        positive=Decimal(result["base_owner_cash_flow_usd_millions"])>0
        pct=Decimal(result["purchase_size_percent"]) if result.get("purchase_size_percent") else None
        result["conviction"]="High" if price<=low*Decimal("0.80") and positive and known_all and pct is not None and pct<=Decimal("1") else "Low"
    pct=Decimal(result["purchase_size_percent"]) if result.get("purchase_size_percent") else None
    liquidity_score=2 if pct is not None and pct<=Decimal("0.5") else (1 if pct is not None and pct<=Decimal("1") else 0)
    data=json.loads((run_dir/"facts.json").read_text(encoding="utf-8")) if (run_dir/"facts.json").exists() else {}
    score_persona_criteria(result,run_dir,data)
    return result

def display_number(value, places=2):
    if value is None:
        return "not known"
    quantum = Decimal(1).scaleb(-places)
    return f"{Decimal(str(value)).quantize(quantum, rounding=ROUND_HALF_UP):,.{places}f}"


def worksheet_display(result):
    """Save the rounded figures checked by the numeric hook alongside full precision inputs."""
    places = {
        "base_owner_cash_flow_usd_millions": 3, "diluted_shares_millions": 3,
        "low_equity_value_usd_millions": 2, "low_value_per_share_usd": 2,
        "mid_value_per_share_usd": 2, "last_eligible_close_usd": 2,
    }
    return {key: display_number(result.get(key), digits) for key, digits in places.items()}


def format_output(result, persona):
    f = display_number
    display_values = result.get("display_values") or worksheet_display(result)
    insight=persona.get("insight","No filing-supported insight is available.")
    insight=re.sub(r"^Insight:\s*", "", insight, flags=re.I)
    lines = ["Why it may be cheap—or why it is not", "", persona.get("analysis", "Evidence-bound analysis unavailable."), f"Ticker: {result['ticker']}"]
    if result.get("correction_note"):
        lines.extend(["", "Correction record", "", result["correction_note"]])
    for status in ("market_data_status", "persona_status"):
        if result.get(status):
            lines.extend(["", result[status]])
    inputs=result.get("inputs",{})
    if inputs.get("net_income",{}).get("accession"):
        net = inputs["net_income"]
        shares = inputs["diluted_shares"]
        if result.get("base_owner_cash_flow_usd_millions") is not None:
            lines.extend(["", "Matched annual inputs", "",
                          f"Accession: {net['accession']}; form: {net['form']}; period: {net['period_start']} through {net['period_end']}."])
            if net.get("source_unit") and shares.get("source_unit"):
                lines.append(f"Source units: {net['source_unit']}, except {shares['source_unit']}.")
            for key in ("net_income", "depreciation_and_amortization", "property_additions", "diluted_shares"):
                item = inputs[key]
                numbers = item.get("source_lines") or ([item["source_line"]] if item.get("source_line") else [])
                locators = ", ".join(f"saved-text line {n}" for n in numbers)
                evidence = ", ".join(filter(None, (item.get("source_path"), locators)))
                amount = f"{item['tag']}: {Decimal(item['value']):,} {item['unit']}"
                lines.append(f"{amount}; {evidence}." if evidence else f"{amount}.")
    lines.extend(["", "Owner cash flow formula: after-tax earnings + depreciation and amortization − capital expenditures."])
    if result.get("base_owner_cash_flow_usd_millions") is not None and inputs.get("net_income"):
        lines.append(f"Owner cash flow arithmetic: {Decimal(inputs['net_income']['value'])/Decimal(1_000_000)} + {Decimal(inputs['depreciation_and_amortization']['value'])/Decimal(1_000_000)} − {abs(Decimal(inputs['property_additions']['value']))/Decimal(1_000_000)} = {result['base_owner_cash_flow_usd_millions']} USD millions.")
    lines.extend([f"Owner cash flow: {display_values['base_owner_cash_flow_usd_millions']} USD millions ({result['source_basis']}); period: {result['period'] or 'not known'}.", f"Diluted shares: {display_values['diluted_shares_millions']} million.", "Valuation assumptions: low case haircut 20.0%, growth 0.0%, required return 12.0%; midpoint haircut 0.0%, growth 2.0%, required return 10.0%.", f"Low-case equity value: {display_values['low_equity_value_usd_millions']} USD millions; low-case value per share: {display_values['low_value_per_share_usd']} USD; midpoint: {display_values['mid_value_per_share_usd']} USD.", f"Last eligible close: {display_values['last_eligible_close_usd']} USD per share ({result.get('price_date','not known')}).", f"View: {result['view']}. Conviction: {result['conviction']}.", "", "Criterion scores (number, source tag, period, and arithmetic are shown; unavailable inputs receive zero under the supplied criteria):"])
    for name,score in result.get("criterion_scores",{}).items():
        lines.append(f"- {name.replace('_',' ').title()}: {score['score']}/2; {score['basis']}; number: {score['number']}; filing tag: {score['filing_tag']}; period: {score['period']}; calculation: {score['calculation']}.")
    lines.extend(["", "What the next filing must show to change the view: comparable reported-after-spin after-tax earnings, depreciation and amortization, capital spending, and diluted shares for a complete matching period, plus any inherited debt or restrictions.", "", "Insight: "+insight, ""])
    # This liquidity calculation is deliberately appended in code after the persona model call.
    median=result.get("median_daily_dollar_volume_usd")
    pct=Decimal(result["purchase_size_percent"]) if result.get("purchase_size_percent") else None
    display = result.get("liquidity_display") or {
        "median_usd": f(median), "purchase_percent": f"{f(pct,1)}%",
    }
    lines.append(f"Liquidity: $10,000 purchase / {display['median_usd']} median daily dollar volume = {display['purchase_percent']}; dates: {result.get('volume_start_date','not known')} to {result.get('volume_end_date','not known')}." if median else "Liquidity: not known; saved daily volume is unavailable.")
    return "\n".join(lines)+"\n"

def main():
    p=argparse.ArgumentParser(); p.add_argument("run_dir",type=Path); p.add_argument("ticker")
    p.add_argument("--form10-evidence",type=Path); p.add_argument("--form10-accession")
    p.add_argument("--distribution-date")
    p.add_argument("--offline",action="store_true",help="Use only saved close and persona evidence; make no API calls.")
    p.add_argument("--filing-only",action="store_true",help="Calculate from filing and market data without a persona call.")
    a=p.parse_args()
    run_dir=a.run_dir.resolve(); result=assemble(run_dir,a.ticker,form10_evidence=a.form10_evidence,form10_accession=a.form10_accession,distribution_date=a.distribution_date)
    if a.offline:
        apply_saved_market_data(result,run_dir)
    else:
        try:
            save_market_data(result,run_dir)
        except CloseReaderError:
            result["market_data_status"] = "Market data request failed. No fresh closing price was used."
    calculate_liquidity(result,run_dir)
    if a.offline or a.filing_only:
        persona = offline_persona(result, run_dir)
    else:
        try:
            persona = persona_call(result, run_dir)
        except (RuntimeError, ValueError):
            result["persona_status"] = "The persona call failed. The worksheet uses the filing calculations."
            persona = offline_persona(result, run_dir)
        else:
            (run_dir/"persona_model_call.json").write_text(json.dumps(persona,indent=2)+"\n")
    result["display_values"] = worksheet_display(result)
    out=run_dir/"worksheet.json"; out.write_text(json.dumps(result,indent=2)+"\n")
    report=format_output(result,persona); path=run_dir/"worksheet.md"; path.write_text(report, encoding="utf-8")
    supplemental=[a.form10_evidence] if a.form10_evidence else []
    validate_report(path, a.run_dir.resolve(), supplemental_paths=supplemental)
    if a.offline:
        (run_dir/"worksheet_offline_proof.json").write_text(json.dumps({"status":"PASS","network_calls":0,"model_calls":0,"saved_evidence_only":True,"form10_evidence":str(a.form10_evidence.resolve()) if a.form10_evidence else None},indent=2)+"\n")
    print(f"Worksheet: {path}")
    return 0
if __name__=="__main__": raise SystemExit(main())

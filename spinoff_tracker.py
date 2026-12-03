"""Evidence and decision records for the joined desk."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from worksheet import CONFIG, low_case_equity

CASH_FIELDS = "comparable full-year earnings, depreciation and amortization, and capital expenditures"
TRIGGER = "Review the next filing that establishes a comparable post-spin full-year owner cash flow at or above this snapshot’s standalone cash-flow hurdle."


def read_json(path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else default


def save_json(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def number(value):
    try:
        result = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("Enter a finite number.") from exc
    if not result.is_finite() or abs(result) > Decimal("1e18"):
        raise ValueError("Enter a finite number with magnitude at most 1e18.")
    return result


def price_hurdle(price, shares, case):
    price, shares = number(price), number(shares)
    low_case_equity(Decimal(0), case)
    if price <= 0 or shares <= 0:
        raise ValueError("Price and diluted shares must be positive.")
    haircut, growth, required = (Decimal(case[key]) for key in ("haircut", "growth_rate", "required_return"))
    return price * shares * (required - growth) / (1 - haircut)


def apply_cost(base, included, replacement):
    base, included, replacement = map(number, (base, included, replacement))
    if min(included, replacement) < 0:
        raise ValueError("Included and replacement costs must be nonnegative.")
    return base - (replacement - included)


def scenario(decision, increment):
    increment = number(increment)
    base = next((decision.get(key) for key in ("standalone_cash_flow", "cash_flow_after_verified_costs", "filed_cash_flow")
                 if decision.get(key) is not None), None)
    if base is None:
        raise ValueError("A comparable annual cash-flow basis is required.")
    shares = number(decision["diluted_shares_millions"])
    if shares <= 0:
        raise ValueError("Positive diluted shares are required.")
    adjusted = number(base) - increment
    return {
        "label": "Hypothetical annual after-tax cost, relative to the displayed basis",
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "ticker": decision.get("ticker"),
        "decision_snapshot": decision.get("recorded_at"),
        "incremental_cost_usd_millions": str(increment),
        "starting_cash_flow_usd_millions": str(base),
        "scenario_cash_flow_usd_millions": str(adjusted),
        "low_case": decision["low_case"],
        "diluted_shares_millions": str(shares),
        "low_value_per_share_usd": str(low_case_equity(adjusted, decision["low_case"]) / shares),
    }


def window_still_open(first_price, observed):
    if not first_price or not first_price.get("trading_date") or not observed:
        return False
    start = date.fromisoformat(first_price["trading_date"])
    end = date.fromisoformat(observed)
    # Weekdays give an upper bound without inventing an exchange session date.
    possible_sessions = sum((start + timedelta(days=offset)).weekday() < 5
                            for offset in range(1, (end - start).days + 1))
    return possible_sessions < 20


def screen_candidates(snapshot, evaluation):
    records = {str(row["cik"]): row for row in snapshot.get("records", [])}
    result = []
    for scored in evaluation.get("records", []):
        row = records[str(scored["cik"])]
        checks = []
        facts = row.get("facts") or {}
        distribution = (facts.get("distribution_date") or {}).get("value")
        observed = snapshot.get("run_date")
        for factor in scored["factors"]:
            if factor["status"] != "missing":
                continue
            factor_id = factor["id"]
            if factor_id == "relative_company_size":
                if not facts.get("spinoff_total_assets"):
                    checks.append(("Filing input missing", "Find the spinoff’s total assets in the Form 10."))
                if not row.get("parent_total_assets"):
                    checks.append(("Filing input missing", "Find the parent’s comparable asset figure."))
                if facts.get("spinoff_total_assets") and row.get("parent_total_assets"):
                    checks.append(("Filing input unusable", "Verify comparable asset units and a positive parent asset figure."))
            elif not distribution:
                checks.append(("Filing input missing", "Find the filed distribution date."))
            elif factor_id == "insider_open_market_buying":
                checks.append(("Observation pending", "Complete the Form 4 review for the insider observation window."))
            elif not row.get("trading_proof"):
                checks.append(("Trading evidence missing", "Confirm regular-way trading in the saved filings."))
            elif row.get("price_status") == "window_open" or (
                row.get("price_status") is None and window_still_open(row.get("first_price"), observed)
            ):
                checks.append(("Observation window open", "Check for the 20-trading-day close."))
            else:
                checks.append(("Price provider has no usable close for this check",
                               "Check for the 20-trading-day close." if row.get("first_price")
                               else "Retrieve the first regular close after distribution."))
        if distribution and observed and (date.fromisoformat(observed) - date.fromisoformat(distribution)).days <= 30:
            checks.append(("Insider observation window open", "Recheck Form 4 filings when the observation window closes."))
        if not scored["rankable"] and row["stage"] != "in_window":
            checks.append((f"Screen stage: {row['stage']}", "Check the next registration or distribution filing."
                           if row["stage"] in {"registered", "listing_approved", "trading"} else "Open for filing research."))
        if not checks:
            checks.append(("Inputs available", "Review separation costs and the price hurdle."))
        result.append({**scored, "checks": [list(check) for check in dict.fromkeys(checks)]})
    return result


def citation(source, anchor):
    lines = source["text"].splitlines()
    matches = [(idx, line) for idx, line in enumerate(lines, 1) if anchor in line]
    if len(matches) != 1:
        return None
    idx, quote = matches[0]
    return {key: source[key] for key in ("accession", "url", "file")} | {"line": idx, "quote": quote}


# Each reading is tied to a specific saved filing revision and exact text anchor.
MSGR_ACCESSION = "0001193125-26-409182"
MSGR_PARENT_FILINGS = {
    "0001193125-26-409143": "https://www.sec.gov/Archives/edgar/data/1636519/000119312526409143/d126791d8k.htm",
    "0001193125-26-434274": "https://www.sec.gov/Archives/edgar/data/1636519/000119312526434274/d178604d8k.htm",
}
MSGR_TERMS = (
    ("IT and corporate services", "MSG Sports provides IT and corporate services. Rangers pays fees and provides some services back.",
     "Recurring during transition. The agreement points to service-specific terms in its schedules and provides for a revised schedule after termination of the MSG Entertainment service arrangement. Replacement cost is unknown.",
     (("information", "transition services to MSG Sports. The Company expects"),
      ("EX-10.1", "Rangersco shall pay to Knicksco the fee set forth"),
      ("EX-10.1", "forth opposite the description of such Knicksco Service in Schedule A"),
      ("EX-10.1", "Knicksco shall deliver to Rangersco a revised Schedule A"))),
    ("Training center", "Rangers provides space. MSG Sports pays annual rent and reimburses certain costs.",
     "Recurring. Ten-year term and annual rent increases.",
     (("information", "Training Center with a term of 10 years."),
      ("information", "rent for the immediately preceding contract year."))),
    ("Arena", "MSG Entertainment, a related company, owns and operates The Garden. Rangers uses it under a license.",
     "Recurring. The Form 10 gives an expiry in 2055. Standalone net cost is unknown.",
     (("information", "Our Arena License Agreement for The Garden expires in 2055."),)),
    ("Group ticket sales", "Rangers sells tickets for MSG Sports. MSG Sports pays commission and reimburses its share of certain costs.",
     "Recurring. The initial term ends June 30, 2027, with automatic annual renewal.",
     (("information", "MSG Sports pays the Company a 7.5%"),
      ("information", "commission on gross revenue derived from group ticket sales placed on behalf of MSG Sports by the Company"))),
    ("Distribution", "The parent transfers the Rangers business. Subject to the agreements, MSG Sports pays pre-distribution transaction expenses. Each party bears its post-distribution expenses.",
     "One-time transaction. The payer rule changes at distribution.",
     (("information", "11:59 p.m., New York City time, on October 26, 2026. For most"),
      ("EX-2.1", "all costs and expenses incurred on or prior to the Distribution Date"),
      ("EX-2.1", "expenses incurred after the Distribution Date."))),
    ("Financing", "The Rangers credit agreement provides a senior secured revolver. The desk has no quantified parent financing support.",
     "Ongoing facility. Parent funding and incremental standalone financing costs are unknown.",
     (("information", "provides for a senior secured revolving credit facility of $250 million"),)),
    ("Tax allocation", "The Form 10 says MSG Sports generally bears pre-distribution income taxes, with exceptions.",
     "Allocation changes at distribution. Net settlement is unknown.",
     (("information", "generally responsible for all of our U.S. federal, state, local and other applicable income taxes"),
      ("EX-10.2", "Spinco shall assist in the preparation of any Tax Returns"))),
)


def audit_arrangements(record, form10, run_dir, registry_path, root, client=None):
    from equity_research_data import decode_resource, resource_to_plain_text
    from seeker import extract_distribution_date, parse_submission_documents, select_information_document

    filing = record.get("classification_filing") or {}
    accession, url, cik = (filing.get("accession"), filing.get("url"), record.get("cik"))
    evidence_dir = run_dir / "separation_sources"
    evidence_dir.mkdir(exist_ok=True)
    sources = {}

    def store(key, text, source_url, source_accession):
        target = evidence_dir / f"{key}.txt"
        target.write_text(text, encoding="utf-8")
        sources[key] = {"text": text, "file": str(target.relative_to(run_dir)), "url": source_url,
                        "accession": source_accession, "sha256": hashlib.sha256(target.read_bytes()).hexdigest()}

    if accession and re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession):
        candidate = Path("raw/sec") / f"CIK{int(cik or 0):010d}" / f"Form10_{accession}.txt"
        locations = [registry_path.parent / candidate] if registry_path else []
        locations.extend(path / candidate for path in sorted((root / "lab06_runs").glob("SEEKER_*")))
        saved = next((path for path in locations if path.is_file()), None)
        submission = saved.read_text(encoding="utf-8", errors="replace") if saved else None
        if submission is None and client and url and accession.replace("-", "") in url.replace("-", ""):
            try:
                submission = decode_resource(client.fetch(url))
            except (OSError, RuntimeError):
                pass
        if submission:
            documents = parse_submission_documents(submission, url or "")
            info = select_information_document(documents)
            if info and form10 is None:
                store("information", info.text, url, accession)
            for document in documents:
                if re.fullmatch(r"EX-(?:2|10)\.\d+", document.form_type):
                    store(document.form_type, document.text, url, accession)
    if form10 and form10.is_file():
        store("information", form10.read_text(encoding="utf-8"), url, accession)

    parent_links = {
        item.get("accession"): item.get("url") for item in record.get("parent_disclosures") or []
    }
    if record.get("ticker") == "MSGR" and cik == 2132873:
        parent_links.update(MSGR_PARENT_FILINGS)
    for parent_accession, parent_url in parent_links.items():
        if not (parent_url and parent_accession):
            continue
        digits = parent_accession.replace("-", "")
        location = registry_path.parent if registry_path else root / "lab06_runs"
        matches = sorted(location.glob(f"raw/sec/CIK*/parent_CIK*/parent_8-K_{digits}.txt"))
        if parent_accession in MSGR_PARENT_FILINGS:
            saved = root / "runs/lab07/MSGR_evidence" / f"Parent_8-K_{parent_accession}.txt"
            if saved.is_file():
                matches.insert(0, saved)
        key = f"parent_{digits}"
        if matches:
            store(key, matches[0].read_text(encoding="utf-8"), parent_url, parent_accession)
        elif client and digits in parent_url.replace("-", ""):
            try:
                store(key, resource_to_plain_text(client.fetch(parent_url)), parent_url, parent_accession)
            except (OSError, RuntimeError):
                pass

    rows = []
    for title, description, timing, anchors in MSGR_TERMS if accession == MSGR_ACCESSION else ():
        quotes = [match for key, anchor in anchors if key in sources
                  if (match := citation(sources[key], anchor))]
        status = ("supported" if len(quotes) == len(anchors)
                  else "source could not be retrieved" if any(key not in sources for key, _ in anchors)
                  else "source retrieved; cited line could not be verified")
        rows.append({"arrangement": title, "status": status,
                     "description": description if status == "supported" else "Unknown",
                     "timing": timing if status == "supported" else "Unknown", "citations": quotes})
    if accession == MSGR_ACCESSION:
        disclosure = citation(sources["information"], "expenses or selling, general and administrative expenses, as applicable. The adjustment was derived by comparing contractual payments") if "information" in sources else None
        rows.append({
            "arrangement": "Transition services replacement cost",
            "status": "term undisclosed" if disclosure else "source could not be retrieved",
            "description": "The annual pro forma embeds USD 28.939 million in contractual TSA payments before tax. The comparable after-tax baseline and replacement cost are unknown." if disclosure else "Unknown",
            "timing": "After TSA services change or end.",
            "citations": [disclosure] if disclosure else [],
        })
    else:
        categories = {
            "Transition services": r"transition services agreement",
            "Facilities": r"training center|facilities lease|office lease|lease agreement",
            "Distribution": r"separation and distribution agreement|distribution agreement",
            "Financing": r"credit agreement|revolving credit|parent guarantee",
            "Tax allocation": r"tax matters agreement|tax disaffiliation agreement",
            "Employee obligations": r"employee matters agreement",
        }
        for arrangement, pattern in categories.items():
            quotes = []
            for source in sources.values():
                for line in source["text"].splitlines():
                    if 50 < len(line) < 2500 and re.search(pattern, line, re.I):
                        quote = citation(source, line)
                        if quote:
                            quotes.append(quote)
                            break
            if quotes:
                rows.append({"arrangement": arrangement, "status": "review pending",
                             "description": "Filing mentions this arrangement. Service, payer and cost need review.",
                             "timing": "Unknown", "citations": quotes})
        if not rows:
            rows.append({"arrangement": "Separation terms",
                         "status": "review pending" if sources else "source could not be retrieved",
                         "description": "Locate the agreement and confirm its terms.",
                         "timing": "Unknown", "citations": []})
    parent_sources = [source for key, source in sources.items() if key.startswith("parent_")]
    if accession == MSGR_ACCESSION and "information" in sources:
        parent_letter = citation(sources["information"], "I am pleased to report that the previously announced")
        if parent_letter:
            rows.append({"arrangement": "Parent stockholder letter", "status": "supported",
                         "description": "The letter in the Form 10 confirms the parent’s separation announcement.",
                         "timing": "The letter supplies no recurring replacement cost.", "citations": [parent_letter]})
    parent_terms = (
        ("Parent confirmation of transition services", "MSG Sports confirms that both companies provide transition services and that the agreement sets fees.",
         "Recurring during transition. The parent summary supplies no comparable after-tax replacement cost.",
         "0001193125-26-409143", "On September 30, 2026, the Registrant and MSGS Spinco entered into a Transition Services"),
        ("Employee plans", "The parent permits some continued participation. Each company generally bears responsibility for its own employees and plans.",
         "Allocation changes at distribution. Net transition payments are unknown.",
         "0001193125-26-409143", "retirement savings plan. Effective as of the Distribution date, MSGS Spinco"),
        ("Distribution completion", "MSG Knickerbockers confirms the transfer of all Rangers common stock to its stockholders.",
         "One-time transfer completed on October 26, 2026.",
         "0001193125-26-434274", "On October 26, 2026, the Registrant distributed all of the issued and outstanding shares"),
        ("NHL consent", "The parent and Rangers entered the NHL consent agreement. The filing gives no recurring payment.",
         "Entered on October 23, 2026. Subject to exceptions, future ownership, venue or certain asset transfers require NHL consent.",
         "0001193125-26-434274", "and certain of their subsidiaries, entered into a Transfer Consent Agreement with the National Hockey League"),
    )
    if record.get("ticker") == "MSGR":
        for arrangement, description, timing, parent_accession, anchor in parent_terms:
            parent = sources.get(f"parent_{parent_accession.replace('-', '')}")
            quote = citation(parent, anchor) if parent else None
            rows.append({"arrangement": arrangement,
                         "status": "supported" if quote else "source could not be retrieved" if not parent
                         else "source retrieved; cited line could not be verified",
                         "description": description if quote else "Unknown",
                         "timing": timing if quote else "Unknown", "citations": [quote] if quote else []})
    else:
        rows.append({"arrangement": "Separate parent filing", "status": "review pending" if parent_sources else "source could not be retrieved",
                     "description": "Compare the parent disclosure with the issuer agreement before using a cost.",
                     "timing": "Unknown", "citations": []})
    date_sources = []
    for source in [sources.get("information"), *parent_sources]:
        if source is None:
            continue
        found = extract_distribution_date(source["text"], form="filing",
                                          accession=source["accession"], url=source["url"])
        if found:
            quote = citation(source, found["source"]["quote"])
            if quote:
                date_sources.append((found["value"], quote))
    if len({value for value, quote in date_sources}) > 1:
        rows.append({"arrangement": "Distribution timing", "status": "conflicting disclosures",
                     "description": "The issuer and parent disclosures state different distribution dates. Confirm the effective date.",
                     "timing": "Unresolved", "citations": [quote for _, quote in date_sources]})
    return rows, {key: {k: v for k, v in source.items() if k != "text"} for key, source in sources.items()}


def verified_quotes(quotes, run_dir):
    if not quotes:
        return False
    for quote in quotes:
        path = run_dir / quote["file"]
        if not path.resolve().is_relative_to((run_dir / "separation_sources").resolve()):
            raise ValueError("Review citations must refer to saved separation sources.")
        lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
        line = quote["line"]
        if not 1 <= line <= len(lines) or lines[line - 1] != quote["quote"]:
            return False
    return True


def reviewed_costs(review, decision, run_dir):
    """Apply only comparable after-tax pairs backed by exact saved filing quotes."""
    results = []
    for item in review:
        quotes = item.get("citations", [])
        verified = verified_quotes(quotes, run_dir)
        status = item.get("status")
        row = {"arrangement": item["arrangement"], "status": status if verified else "source could not be verified",
               "description": item.get("description", "Unknown") if verified else "Unknown",
               "timing": item.get("timing", "Unknown") if verified else "Unknown",
               "citations": quotes if verified else []}
        if (verified and status == "supported" and item.get("basis_accession") == decision["basis_accession"]
                and item.get("basis_period") == decision["period"]
                and item.get("units") == "annual after-tax USD millions"
                and decision["filed_cash_flow"] is not None):
            included = number(item["included"])
            replacement = number(item["replacement"])
            increment = -apply_cost(0, included, replacement)
            row.update(included=str(included), replacement=str(replacement), increment=str(increment))
        results.append(row)
    if len({row["arrangement"] for row in results}) != len(results):
        raise ValueError("Record one reviewed cost per arrangement.")
    return results


def build_decision(ticker, worksheet, manifest, run_dir, audit, sources, cost_review=()):
    case = CONFIG["low_case"]
    price, price_date = (worksheet.get(key) for key in ("last_eligible_close_usd", "price_date"))
    shares = worksheet.get("diluted_shares_millions")
    basis_input = (worksheet.get("inputs") or {}).get("net_income") or {}
    basis_accession = basis_input.get("accession")
    share_input = (worksheet.get("inputs") or {}).get("diluted_shares") or {}
    if shares is None and share_input.get("unit") == "shares" and share_input.get("accession") and share_input.get("value") is not None:
        shares = str(number(share_input["value"]) / Decimal(1_000_000))
    hurdle = None
    missing = []
    try:
        if not price_date:
            raise ValueError("Dated regular close required.")
        date.fromisoformat(price_date)
        hurdle = price_hurdle(price, shares, case)
    except (TypeError, ValueError, InvalidOperation):
        missing.append("Obtain a dated positive regular close and a cited positive diluted share count.")
    filed = worksheet.get("base_owner_cash_flow_usd_millions")
    if filed is None:
        missing.append(f"Obtain {CASH_FIELDS} for one comparable period.")
    accession_set = {item.get("accession_number") for item in manifest.get("documents", [])}
    accession_set.update(item.get("accession") for item in sources.values())
    accession_set.update((basis_accession, share_input.get("accession")))
    decision = {
        "version": 1, "ticker": ticker, "recorded_at": datetime.now(timezone.utc).isoformat(),
        "price": price, "price_date": price_date, "diluted_shares_millions": shares,
        "share_accession": share_input.get("accession"), "low_case": case,
        "hurdle_usd_millions": str(hurdle) if hurdle is not None else None,
        "filed_cash_flow": filed, "period": worksheet.get("period"), "basis": worksheet.get("source_basis"),
        "basis_accession": basis_accession, "basis_period_end": basis_input.get("period_end"),
        "filing_accessions": sorted(filter(None, accession_set)), "separation": audit, "sources": sources,
        "trigger": TRIGGER, "evidence_needed": missing,
    }
    entries = cost_review.get("arrangements", []) if isinstance(cost_review, dict) else cost_review
    reviewed = reviewed_costs(entries, decision, run_dir)
    decision["separation"].extend(reviewed)
    costs = [row for row in reviewed if "increment" in row]
    adjusted = number(filed) - sum(number(row["increment"]) for row in costs) if costs else None
    decision["cash_flow_after_verified_costs"] = str(adjusted) if adjusted is not None else None
    scope = cost_review.get("coverage", {}) if isinstance(cost_review, dict) else {}
    coverage_quotes = scope.get("citations", [])
    complete = (
        adjusted is not None
        and len(costs) == len(reviewed)
        and scope.get("all_material_recurring_costs_reviewed") is True
        and verified_quotes(coverage_quotes, run_dir)
    )
    decision["standalone_cash_flow"] = str(adjusted) if complete else None
    if complete:
        decision["separation"].append({
            "arrangement": "Review coverage", "status": "supported",
            "description": "The reviewed cost pairs cover all material recurring separation costs.",
            "timing": "Comparable annual after-tax basis.", "citations": coverage_quotes,
        })
    else:
        missing.append("Verify material recurring separation obligations, the amounts embedded in the annual basis, and comparable after-tax replacement costs.")
    driving = adjusted if adjusted is not None else number(filed) if filed is not None else None
    decision["view"] = (
        "The available cash-flow basis is below the price hurdle." if driving is not None and hurdle is not None and driving < hurdle
        else "The reviewed standalone cash flow reaches the price hurdle." if complete and hurdle is not None
        else "The available cash-flow basis reaches the hurdle. Standalone cash flow still needs support."
        if driving is not None and hurdle is not None else "Evidence needed to assess the price."
    )
    return decision


def prior_decision(run_dir, ticker):
    for path in sorted(run_dir.parent.glob("DESK_*/decision_tracker.json"), reverse=True):
        if path.parent.name >= run_dir.name or not (path.parent / "run_manifest.json").is_file():
            continue
        past = read_json(path)
        if past["ticker"] == ticker:
            return past
    return None


def compare_trigger(current, previous):
    if previous is None:
        return {"status": "still unresolved", "detail": "First saved decision."}
    result = {"status": "still unresolved", "previous_snapshot": previous["recorded_at"],
              "previous_hurdle_usd_millions": previous["hurdle_usd_millions"],
              "previous_basis_accession": previous["basis_accession"]}
    end = current["basis_period_end"]
    prior_end = previous["basis_period_end"]
    result["new_accessions"] = sorted(set(current["filing_accessions"]) - set(previous["filing_accessions"]))
    if (current["basis_accession"] in result["new_accessions"] and end and (not prior_end or end > prior_end)
            and "reported-after-spin" in current["basis"] and current["filed_cash_flow"] is not None
            and previous["hurdle_usd_millions"] is not None):
        meets = number(current["filed_cash_flow"]) >= number(previous["hurdle_usd_millions"])
        result.update(status="met" if meets else "contradicted",
                      detail="A new comparable post-spin annual filing reaches the prior hurdle." if meets
                      else "A new comparable post-spin annual filing remains below the prior hurdle.")
    else:
        result["detail"] = "No new comparable post-spin annual basis establishes the trigger outcome."
    return result


def format_decision(data):
    def shown(key):
        return data.get(key) if data.get(key) is not None else "unknown"

    hurdle = data["hurdle_usd_millions"]
    rounded = f"{Decimal(hurdle):.1f}" if hurdle is not None else "unknown"
    lines = [
        "## Spinoff Decision Tracker", "", data["view"], "",
        f"Regular close (USD per share): {shown('price')} on {shown('price_date')}.",
        f"Diluted shares (millions): {shown('diluted_shares_millions')}.",
        f"Required annual owner cash flow (USD millions): {rounded}.",
        f"Low case fraction assumptions: {data['low_case']['required_return']} return, {data['low_case']['growth_rate']} growth, {data['low_case']['haircut']} haircut.",
        f"Filed annual owner cash-flow basis (USD millions): {shown('filed_cash_flow')}. {shown('period')}. {shown('basis')}.",
        f"Annual cash flow after verified adjustments (USD millions): {shown('cash_flow_after_verified_costs')}.",
        f"Standalone annual owner cash flow (USD millions): {shown('standalone_cash_flow')}.",
        "", "Evidence needed", *[f"- {item}" for item in data["evidence_needed"]],
        "", "### Separation audit",
    ]
    for item in data["separation"]:
        lines.extend(["", f"**{item['arrangement']} — {item['status']}**", item["description"], item["timing"]])
        if "increment" in item:
            lines.append(f"Annual after-tax USD millions: {item['included']} included, {item['replacement']} replacement, {item['increment']} incremental.")
        for quote in item["citations"]:
            lines.append(f"> {quote['quote']}")
            lines.append(f"Accession {quote['accession']}, {quote['file']}, line {quote['line']}. {quote['url']}")
    check = data["trigger_review"]
    lines.extend(["", "### Decision review", data["trigger"],
                  f"Trigger status: {check['status']}. {check['detail']}"])
    if check.get("previous_snapshot"):
        lines.append(f"Compared with the snapshot recorded {check['previous_snapshot']}.")
    if check.get("new_accessions"):
        lines.append(f"New accessions: {', '.join(check['new_accessions'])}.")
    return "\n".join(lines) + "\n"

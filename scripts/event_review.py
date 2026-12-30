#!/usr/bin/env python3
"""Review a four-state forecast or an unscored qualitative event."""
import argparse
import hashlib
import json
import re
from urllib.parse import parse_qsl, urlsplit
from datetime import datetime, date, timezone
from functools import wraps
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from decision_boundaries import analyze, probability
from evaluate_scenarios import finite, loads
from asset_impacts import map_product


def require(condition, message):
    if not condition:
        raise ValueError(message)


def validated(fn):
    """Report malformed JSON structures consistently to the CLI and library callers."""
    @wraps(fn)
    def run(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except KeyError as exc:
            raise ValueError(f"Missing field or reference: {exc}") from exc
        except (TypeError, AttributeError, IndexError, OverflowError) as exc:
            raise ValueError("Invalid input type, range or structure") from exc
    return run


def instant(value):
    require(isinstance(value, str) and re.fullmatch(
        r"\d{4}-\d\d-\d\dT\d\d:\d\d(?::\d\d(?:\.\d{1,6})?)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)",
        value), "ISO timestamp with explicit timezone required")
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    require(stamp.utcoffset() is not None, "Timezone required")
    return stamp


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def read(path):
    return loads(path.read_bytes())


def as_json(value):
    return json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n"


def receipt_digest(receipt):
    payload = {k:v for k,v in receipt.items() if k != "receipt_sha256"}
    return digest(json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False).encode())


def check_receipt(receipt, data, forecast_digest):
    """Check current receipts and the original unsealed pending format."""
    keys = {"event_id","forecast_sha256","registered_locally_at","timing",
            "reviewed_at","resolution","evidence"}
    if "receipt_version" in receipt or "receipt_sha256" in receipt:
        keys.update(("receipt_version","receipt_sha256"))
        require(receipt["receipt_version"] == 2 and receipt["receipt_sha256"] == receipt_digest(receipt),
                "Registration receipt checksum mismatch")
    require(set(receipt) == keys and receipt["event_id"] == data["event_id"]
            and receipt["forecast_sha256"] == forecast_digest and receipt["evidence"] == []
            and receipt["resolution"] == {"status":"pending","reason":"等待裁决"},
            "Invalid registration receipt")
    registered = instant(receipt["registered_locally_at"])
    require(instant(data["as_of"]) <= registered == instant(receipt["reviewed_at"])
            and registered <= datetime.now(timezone.utc), "Invalid registration time")
    before = registered < instant(data["window_start_inclusive"])
    require(receipt["timing"] == ("before_window" if before else "late_registration"),
            "Receipt timing does not match registration")
    return registered


def transmission(data, **overrides):
    """Keep the original joint distribution separate from counterfactual sliders."""
    result = analyze(data, **overrides)
    weights = result["scenario_probabilities"]
    p = result["parameters"]["event"]
    d = result["parameters"]["shock_given_event"]
    n = result["parameters"]["shock_given_no_event"]
    cash = data.get("same_horizon_cash_return", 0)
    shock = weights[2] + weights[3]
    result.update(shock_probability=shock, no_event_share_of_shocks=weights[3]/shock if shock else None)
    for instrument in data["instruments"]:
        if "mapping" in instrument:
            rule = instrument["mapping"]
            require(instant(rule["as_of"]) <= instant(data["as_of"]), "Mapping unavailable at forecast cutoff")
            require(all(abs(r-v)<1e-9 for r,v in zip(instrument["returns"], map_product(rule))),
                    "Product returns disagree with its mapping")
        out = result["instruments"][instrument["ticker"]]
        out["return_basis"] = instrument.get("mapping", {}).get("kind", "direct_assumption")
        r = out["conditional_returns_after_entry_shift"]
        fee = instrument["round_trip_cost"]
        no = None if n is None else (1-n)*r[0] + n*r[3]
        yes = None if d is None else (1-d)*r[1] + d*r[2]
        slope = p * (r[2]-r[1])
        non_event = 0 if p == 1 else (1-p)*no
        zero = None if abs(slope) < 1e-12 else (fee+cash-non_event-p*r[1])/slope
        out.update(gross_contributions=[w*v for w, v in zip(weights, r)],
                   gross_given_event=yes, gross_without_event=no,
                   gross_shock_increment_given_event=r[2]-r[1],
                   shock_given_event_zero=zero if zero is not None and 0 <= zero <= 1 else None,
                   original_box_worst_excess=out["original_probability_box_worst_net_return"]-cash)
    return result


def source_key(value):
    """Ignore fragments and common analytics tags, keep article identifiers."""
    url = urlsplit(value.strip())
    query = sorted((k, v) for k, v in parse_qsl(url.query, keep_blank_values=True)
                   if not k.casefold().startswith("utm_")
                   and k.casefold() not in {"gclid", "fbclid", "msclkid"})
    if url.scheme in ("http", "https"):
        require(url.hostname and url.username is None, "Check public source URL")
        port = url.port
        standard = 443 if url.scheme == "https" else 80
        domain = (url.hostname.rstrip(".").casefold(), None if port == standard else port)
        return ("web", domain, url.path or "/", tuple(query))
    return (url.scheme, url.netloc, url.path, tuple(query))


def check_publication(item, available, earliest=None):
    """Date-only labels follow the stated availability offset unless timed."""
    stamp = instant(item["published_at"]) if item.get("published_at") is not None else None
    if stamp is not None:
        require(stamp <= available, "Publication later than availability")
        if earliest is not None:
            require(stamp >= earliest, "Publication predates the outcome or full coverage")
    if item.get("published") is not None:
        day = date.fromisoformat(item["published"])
        if stamp is not None:
            require(stamp.date() == day, "Publication date and timestamp disagree")
        else:
            require(day <= available.date(), "Publication day after availability")
            if earliest is not None:
                require(day >= earliest.astimezone(available.tzinfo).date(),
                        "Publication day predates outcome or full coverage")


def event_score(data, record, start, end, checked):
    """Require human adjudication. A missing affirmative report never proves a negative."""
    decision = record["resolution"]
    status = decision["status"]
    require(status in ("pending", "disputed", "yes", "no"), "Unknown status")
    require(decision["reason"].strip(), "Explain decision or missing evidence")
    require(isinstance(record["evidence"],list), "Observation evidence must be a list")
    evidence = {}
    for item in record["evidence"]:
        require(item["id"].strip() and item["id"] not in evidence and item["cluster"].strip()
                and item["url"].strip(), "Missing/duplicate evidence")
        require(item.get("published"), "Publication date required")
        available = instant(item["available_at"])
        require(available <= checked, "Observation evidence not yet available")
        check_publication(item, available)
        if "retrieved_at" in item:
            require(available <= instant(item["retrieved_at"]) <= checked, "Invalid observation retrieval")
        evidence[item["id"]] = item
    p = data["event_probability"]
    score = {"status": status, "reason": decision["reason"], "outcome": None, "brier": None,
             "reference_brier": None, "probability": p}
    if status in ("pending", "disputed"):
        require("outcome" not in decision, "Unresolved outcome must be omitted")
        return score
    require("outcome" not in decision or (type(decision["outcome"]) is int and
            decision["outcome"] == int(status=="yes")), "Inconsistent event labels")
    require(checked >= end and decision["reviewer"].strip(), "Review after close by a named reviewer required")
    ids = decision["evidence_ids"]
    require(isinstance(ids,list) and len(set(ids)) == len(ids), "Repeated or invalid citations")
    cited = [evidence[i] for i in ids]
    require(all(x.get("supports") == status and x.get("verified") is True for x in cited),
            "Review requires verified, directionally consistent evidence")
    require(len({x["cluster"].strip().casefold() for x in cited}) >= 2, "Two independent clusters required")
    require(len({source_key(x["url"]) for x in cited}) >= 2, "Repeated source URL")
    require(not any(x.get("verified") is True and x.get("supports") in {"yes","no"} and x["supports"] != status
                    for x in evidence.values()), "Conflicting evidence must remain disputed")
    earliest = instant(decision["occurred_at"]) if status == "yes" else end
    for item in cited:
        available = instant(item["available_at"])
        check_publication(item, available, earliest)
        require(earliest <= available <= checked, "Evidence unavailable or predates outcome")
    if status == "yes":
        require(start <= instant(decision["occurred_at"]) < end, "Outside forecast window")
        require(decision.get("definition_matched") is True, "Check actor, territory and action")
    else:
        require(instant(decision["coverage_from"]) <= start and instant(decision["coverage_to"]) >= end
                and instant(decision["coverage_to"]) <= checked, "Negative needs whole-window coverage")
    y = int(status == "yes")
    score["outcome"] = y
    if data.get("forecast_type") == "qualitative":
        return score
    score["brier"] = (p-y)**2
    if "reference_probability" in data:
        score["reference_brier"] = (probability(data["reference_probability"], "reference")-y)**2
    return score


def shock_score(data, record, forecast, checked):
    """A threshold added after the fact cannot label a historical supply shock."""
    rule = data.get("shock_rule")
    obs = record.get("shock_observations")
    score = dict(outcome=None, brier=None, status="no_frozen_rule" if not rule else "missing_data")
    if not rule:
        return score
    require(instant(rule["registered_at"]) <= instant(data["as_of"]), "Late shock rule")
    if not obs:
        return score
    for key in ("metric", "unit", "baseline", "source"):
        require(rule[key] and obs[key] == rule[key], "Shock series mismatch: " + key)
    days = rule["consecutive_days"]
    require(type(days) is int and 1 <= days <= len(rule["dates"]), "Bad duration")
    threshold = finite(rule["minimum_loss"], "minimum_loss")
    require(threshold > 0, "Positive loss threshold required")
    dates = [date.fromisoformat(x) for x in rule["dates"]]
    require(dates[0] >= instant(data["as_of"]).date() and
            all((b-a).days == 1 for a,b in zip(dates, dates[1:])), "Non-contiguous or prior shock days")
    require(instant(obs["available_at"]) <= checked and dates[-1] <= instant(obs["available_at"]).date(),
            "Unavailable supply observations")
    run = longest = 0
    for key in rule["dates"]:
        if obs["loss"].get(key) is None:
            return score
        run = run+1 if finite(obs["loss"][key], key) >= threshold else 0
        longest = max(longest, run)
    y = int(longest >= days)
    return dict(status="measured", outcome=y, brier=(forecast["shock_probability"]-y)**2)


def compare_prices(data, record, checked, forecast, state):
    prices = record.get("prices")
    if not prices:
        return {"status": "missing", "rows": {}, "missing": list(forecast["instruments"])}
    dates = [date.fromisoformat(x) for x in prices["dates"]]
    require(len(dates) >= 2 and dates == sorted(set(dates)), "Invalid price window")
    basis = prices["basis"]
    require(basis in ("retrospective", "preregistered"), "Unknown price basis")
    try:
        zone = ZoneInfo(prices["timezone"])
    except ZoneInfoNotFoundError as exc:
        raise ValueError("Invalid market timezone") from exc
    require(prices["field"] == "unadjusted_close" and prices["currency"] and
            instant(data["as_of"]).astimezone(zone).date() <= dates[0] and
            dates[-1] <= checked.astimezone(zone).date(), "Use dated local closing prices")
    if prices.get("available_at"):
        available = instant(prices["available_at"])
        require(dates[-1] <= available.astimezone(zone).date() and available <= checked,
                "Price series not available at review time")
    require(len(set(prices["universe"])) == len(prices["universe"]) and
            set(prices["universe"]) == set(prices["series"]), "Missing or duplicate series")
    if basis == "preregistered":
        protocol = data["price_rule"]
        require(instant(protocol["registered_at"]) <= instant(data["as_of"]), "Late price rule")
        first, last = instant(protocol["first_close"]), instant(protocol["last_close"])
        require(instant(data["as_of"]) < first < last <= instant(prices["available_at"]) <= checked and
                first.astimezone(zone).date() == dates[0] and last.astimezone(zone).date() == dates[-1],
                "Invalid price fixing times")
        for k in ("dates", "benchmark", "currency", "field", "timezone", "universe"):
            require(prices[k] == protocol[k], "Frozen price rule differs: "+k)
        require(set(prices["series"]) == set(protocol["universe"]), "Changed universe")
    rows = {}
    for name, series in prices["series"].items():
        values = series["values"]
        require(len(values) == len(dates) and all(finite(x, name)>0 for x in values), "Incomplete or invalid prices")
        require(series["sources"] and series["unit"], "Price source/unit required")
        if not series.get("context_only"):
            require(series.get("field",prices["field"]) == prices["field"] and
                    series.get("timezone", prices["timezone"]) == prices["timezone"], "Mismatched market/field")
        require(series["unit"] == prices["currency"] or series.get("context_only") is True,
                "Incomparable units require context_only")
        path = [x/values[0]-1 for x in values]
        rows[name] = dict(path=path, change=path[-1], vs_benchmark=None, gross_gap=None, conditional_gap=None,
                          paper_net=None, paper_excess_cash=None)
    benchmark = prices["benchmark"]
    require(benchmark in rows and not prices["series"][benchmark].get("context_only"), "Invalid benchmark")
    for name, row in rows.items():
        if prices["series"][name].get("context_only"):
            continue
        row["vs_benchmark"] = row["change"] - rows[benchmark]["change"]
        if name not in forecast["instruments"]:
            continue
        out = forecast["instruments"][name]
        # A post-selected entry is not the original return basis.
        if basis == "preregistered":
            row["gross_gap"] = row["change"] - sum(out["gross_contributions"])
        if state is not None and basis == "preregistered":
            row["conditional_gap"] = row["change"] - out["conditional_returns_after_entry_shift"][state]
        if basis == "preregistered" and name in protocol.get("paper_long", []):
            row["paper_net"] = row["change"] - next(i["round_trip_cost"] for i in data["instruments"]
                                                     if i["ticker"] == name)
            row["paper_excess_cash"] = row["paper_net"] - data.get("same_horizon_cash_return",0)
    return dict(status=basis, rows=rows, missing=sorted(set(forecast["instruments"])-set(rows)),
                comparison_scope="descriptive_only" if basis == "retrospective" else "declared_protocol")


def qualitative(data, record, start, end, checked):
    """Keep unweighted research notes out of the numerical scoring pipeline."""
    require(data["event_probability"] is None and not {
        "scenarios", "instruments", "reference_probability", "trigger_tree", "price_rule",
        "shock_rule", "outcome", "prices", "shock_observations", "resolution", "brier",
        "shock_probability", "shock_given_event", "shock_given_no_event", "probability",
        "event_probability_sensitivity", "reference_brier", "scenario_probabilities"
    }.intersection(data), "Qualitative notes cannot mix in quantitative forecasts or outcomes")
    require(all(data[k].strip() for k in ("question", "event_definition", "view",
                "probability_reason", "change_trigger")), "Incomplete qualitative view")
    require(data["direction"] in ("yes", "no", "unknown") and
            isinstance(data["unknowns"], list) and data["unknowns"] and
            all(x.strip() for x in data["unknowns"]), "State a direction and the unknowns")
    require(all(data["resolution_rule"][k].strip() for k in ("source","yes","no","unresolved")),
            "Define the source and all resolution rules")
    require(isinstance(data["evidence"],list) and isinstance(data["rationale"],list),
            "Evidence and rationale lists required")
    ids = set()
    normalized = set()
    for item in data["evidence"]:
        key = item["id"].strip().casefold()
        require(all(item[k].strip() for k in ("id","source","url","cluster","retrieved_at","finding"))
                and key not in normalized, "Missing or duplicate source")
        normalized.add(key)
        ids.add(item["id"])
    require(ids and data["rationale"] and all(
        row["statement"].strip() and isinstance(row["sources"], list) and row["sources"]
        and len(set(row["sources"])) == len(row["sources"])
        and set(row["sources"]) <= ids for row in data["rationale"]),
        "Map each reason to recorded sources")
    paths = data["paths"]
    require(isinstance(paths, list) and len(paths) >= 2 and all(
        row["interpretation"].strip() and all(type(v) is bool for k,v in row.items()
                                             if k != "interpretation") for row in paths),
        "Use distinct unweighted explanations with optional boolean conditions")
    require(len({row["interpretation"].strip() for row in paths}) == len(paths), "Repeated path")
    if "registered_locally_at" not in record:
        require(set(record) == {"event_id","forecast_sha256","reviewed_at","resolution","evidence"},
                "Use a separate observation without receipt or pricing fields")
    decision = record["resolution"]
    allowed = {"status","reason"}
    if decision["status"] in ("yes","no"):
        allowed.update(("reviewer","evidence_ids","outcome"))
        allowed.update(("occurred_at","definition_matched") if decision["status"] == "yes"
                       else ("coverage_from","coverage_to"))
    require(set(decision) <= allowed, "Unexpected qualitative resolution fields")
    if "review_after" in data:
        planned = instant(data["review_after"])
        require(end <= planned and (decision["status"] not in ("yes","no") or checked >= planned),
                "Respect the predeclared review time")
    event = event_score(data, record, start, end, checked)
    return dict(version="4.1.7", event_id=data["event_id"], forecast_sha256=record["forecast_sha256"],
                forecast_type="qualitative", score_scope="qualitative_unscored",
                observation_sha256=digest(as_json(record).encode()), reviewed_at=record["reviewed_at"],
                timing=record.get("timing","no_registration_proof"), event=event,
                question=data["question"], view=data["view"], direction=data["direction"],
                probability_reason=data["probability_reason"], paths=paths,
                rationale=data["rationale"], unknowns=data["unknowns"], change_trigger=data["change_trigger"],
                shock=dict(status="not_evaluated", outcome=None, brier=None), state=None,
                forecasts=None, price_comparison=dict(status="missing", rows={}),
                realized_strategy_return=None, execution_status="not_evaluated", calibration="not_established")


@validated
def review(blob, record):
    require(digest(blob) == record["forecast_sha256"], "Forecast digest mismatch")
    data = loads(blob)
    require(data["event_id"].strip() and data["event_id"] == record["event_id"], "Wrong or empty case")
    start, end = instant(data["window_start_inclusive"]), instant(data["window_end_exclusive"])
    cutoff, checked = instant(data["as_of"]), instant(record["reviewed_at"])
    require(cutoff <= start < end and cutoff <= checked <= datetime.now(timezone.utc), "Invalid timeline")
    if {"registered_locally_at","receipt_sha256","receipt_version"}.intersection(record):
        check_receipt(record, data, digest(blob))
    for item in data.get("evidence", []):
        available = instant(item["available_at"])
        require(available <= cutoff, "Forecast evidence after cutoff")
        check_publication(item, available)
        if "retrieved_at" in item:
            require(available <= instant(item["retrieved_at"]) <= cutoff, "Late retrieval in forecast")
    for quote in data.get("quote_snapshots", []):
        require(instant(quote["trade_time"]) <= cutoff, "Quote after forecast cutoff")
        if quote.get("available_at"):
            require(instant(quote["trade_time"]) <= instant(quote["available_at"]) <= cutoff,
                    "Quote unavailable at cutoff")
    for key in ("price_rule", "shock_rule"):
        if key in data:
            require(instant(data[key]["registered_at"]) <= cutoff, "Rule added after cutoff")
    if data.get("forecast_type") == "qualitative":
        return qualitative(data, record, start, end, checked)
    probability(data["event_probability"], "event_probability")
    if "reference_probability" in data:
        probability(data["reference_probability"], "reference_probability")
    forecast = transmission(data)
    event = event_score(data, record, start, end, checked)
    shock = shock_score(data, record, forecast, checked)
    state = {(0,0):0, (1,0):1, (1,1):2, (0,1):3}.get((event["outcome"], shock["outcome"]))
    prices = compare_prices(data, record, checked, forecast, state)
    return dict(version="4.1.7", event_id=data["event_id"], forecast_sha256=digest(blob),
                score_scope="single_record_diagnostic_only", forecast_type=data.get("forecast_type","unknown"),
                timing=record.get("timing","no_registration_proof"),
                observation_sha256=digest(as_json(record).encode()), reviewed_at=record["reviewed_at"],
                event=event, shock=shock, state=None if state is None else "S"+str(state),
                forecasts=forecast, price_comparison=prices, realized_strategy_return=None,
                execution_status="not_evaluated", calibration="not_established")


def summary(result):
    event = result["event"]
    names = {"yes": "已发生", "no": "未发生", "pending": "材料不足，待核",
             "disputed": "证据有分歧，暂不裁决"}
    lines = ["复核时间 " + result["reviewed_at"], "事件判断 · " + names[event["status"]],
             "理由 · " + event["reason"]]
    if event["brier"] is None:
        lines.append("本次不计概率分数。")
    else:
        lines.append(f"事前给定概率 {event['probability']:.2%}，单次 Brier 分数 {event['brier']:.6g}。")
    shock = result.get("shock")
    if shock and shock.get("outcome") in (0, 1):
        lines.append("实际冲击 · " + ("达到事前门槛" if shock["outcome"] else "未达到事前门槛"))
    else:
        lines.append("实际冲击 · 未判定")
    lines.append("以上只复核输入材料。单次结果不能证明预测能力，也不代表交易收益。")
    return "\n".join(lines) + "\n"


def coverage(start, days, ready, first, last):
    """Full days before usable replenishment. Window bounds are inclusive."""
    require(all(type(i) is int for i in (start, days, ready, first, last)),
            "Use whole days only")
    require(1 <= start <= first <= last and days >= 0 and ready >= start,
            "Invalid stock or observation dates")
    need = start + days
    left, right = max(first, need), min(last + 1, ready)
    return dict(window=[first, last], first_day_needing_supply=need,
                uncovered_days_before_arrival=max(0, right - left),
                gap_inclusive=[left, right - 1] if left < right else None,
                actual_production_effect="unknown")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("forecast", type=Path, nargs="?")
    parser.add_argument("observations", type=Path, nargs="?")
    parser.add_argument("--coverage", nargs=5, type=int, metavar=("START", "DAYS", "READY", "FIRST", "LAST"), help="Day numbers from 1, measured at start of day")
    parser.add_argument("--save", type=Path, help="New path only. Never updates the forecast.")
    parser.add_argument("--summary", action="store_true", help="Show a concise review in Chinese")
    args = parser.parse_args()
    try:
        if args.coverage is not None:
            if args.forecast or args.observations or args.summary or args.save:
                parser.error("--coverage is a separate read-only check")
            print(as_json(coverage(*args.coverage)), end="")
            return
        if not args.forecast or not args.observations:
            parser.error("Supply both forecast and observations")
        report = review(args.forecast.read_bytes(), read(args.observations))
        result = as_json(report)
        if args.save:
            with args.save.open("x", encoding="utf8") as handle:
                handle.write(result)
        else:
            print(summary(report) if args.summary else result, end="")
        if args.save and args.summary:
            print(summary(report), end="")
    except (ValueError, KeyError, TypeError, AttributeError, OSError) as exc:
        parser.exit(2, f"Review error: {exc}\n")


if __name__ == "__main__":
    main()

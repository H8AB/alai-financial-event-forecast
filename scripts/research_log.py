#!/usr/bin/env python3
"""Screen a dated candidate file, replay the ledger and report event-level scores."""
import argparse
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean

from event_review import as_json, check_receipt, digest, instant, loads, read, require, review, validated


def screen(candidates, at):
    """Sort by a declared research priority, then by the next information date."""
    seen, rows = set(), []
    for item in candidates:
        start = instant(item["available_at"])
        if start > at:
            continue
        key = item["candidate_id"]
        require(key and key not in seen, "Duplicate candidate")
        seen.add(key)
        finish = instant(item["window_end"])
        require(start < finish and item["source"], "Check candidate timing and source")
        if finish <= at:
            reason = "expired"
        elif not item.get("definition"):
            reason = "missing_definition"
        elif not item.get("transmission"):
            reason = "missing_transmission"
        elif not item.get("next_evidence"):
            reason = "missing_update_trigger"
        else:
            reason = "eligible"
        require(item["priority"] in ("high","normal","low"), "Unknown priority")
        next_at = instant(item["next_check"])
        rows.append(dict(candidate_id=key, reason=reason, priority=item["priority"],
                         next_check=item["next_check"], due=next_at<=at and reason=="eligible"))
    return sorted(rows,key=lambda x: (x["reason"]!="eligible",not x["due"],
                                     ("high","normal","low").index(x["priority"]), instant(x["next_check"])))


def summarize(records):
    # A pending update cannot be silently dropped or counted as a negative.
    seen = set()
    by_group = defaultdict(list)
    for family, event_key, result in records:
        key = event_key.strip().casefold()
        require(family.strip() and key and key not in seen, "Duplicate canonical event in score set")
        seen.add(key)
        if result.get("forecast_type") == "qualitative" or result.get("score_scope") == "qualitative_unscored":
            require(all(result["event"][k] is None for k in ("probability","brier","reference_brier"))
                    and result["state"] is None and result["shock"]["brier"] is None,
                    "A qualitative note cannot carry probability scores")
        by_group[family].append(result)
    output = {}
    for family, group in by_group.items():
        events = [row["event"] for row in group]
        scored = [e for e in events if e["brier"] is not None]
        paired = [e for e in scored if e["reference_brier"] is not None]
        bins = []
        for k in range(5):
            part = [e for e in scored if min(4,int(5*e["probability"]))==k]
            if part:
                bins.append(dict(lower=k/5, upper=(k+1)/5, n=len(part),
                                 forecast=mean(e["probability"] for e in part),
                                 frequency=mean(e["outcome"] for e in part)))
        output[family] = dict(registered=len(group), status_counts=dict(Counter(e["status"] for e in events)),
            scored=len(scored), brier=mean(e["brier"] for e in scored) if scored else None,
            paired_n=len(paired), brier_minus_reference=mean(e["brier"]-e["reference_brier"] for e in paired) if paired else None,
            bins=bins, measured_shocks=sum(r["shock"]["outcome"] is not None for r in group),
            scored_states=sum(r["state"] is not None for r in group),
            retrospective_prices=sum(r["price_comparison"]["status"]=="retrospective" for r in group),
            preregistered_prices=sum(r["price_comparison"]["status"]=="preregistered" for r in group))
    return output


def cohort(data, obs, receipt, result):
    """Conservative local classification. A local timestamp is not independent certification."""
    if receipt is not None:
        registered = check_receipt(receipt, data, result["forecast_sha256"])
        require(registered <= instant(obs["reviewed_at"]), "Observation precedes registration")
        if "registered_locally_at" in obs:
            require(receipt == obs, "Conflicting registration receipts")
    if str(data.get("forecast_type","")).lower().startswith(("synthetic","test","demo")):
        return "synthetic"
    if receipt is None:
        return "no_separate_receipt"
    if (receipt.get("timing") != "before_window" or obs.get("timing") == "late_registration" or
            registered >= instant(data["window_start_inclusive"])):
        return "late_registration"
    if data.get("sample_origin") != "prospective":
        return "not_declared_prospective"
    if not data.get("evidence") or any(
            not all(x.get(k) for k in ("source","cluster","available_at","retrieved_at"))
            for x in data["evidence"]):
        return "incomplete_evidence_timing"
    if any(not q.get("available_at") for q in data.get("quote_snapshots", [])):
        return "incomplete_quote_timing"
    if data.get("price_rule") and registered >= instant(data["price_rule"]["first_close"]):
        return "registration_after_price_start"
    if data.get("shock_rule"):
        first = data["shock_rule"].get("observation_start")
        if not first or registered >= instant(first):
            return "unverified_shock_start"
    if data.get("forecast_type") == "qualitative":
        return "qualitative_before_window"
    return "local_before_window"


@validated
def replay(path):
    book = read(path)
    at = instant(book["as_of"])
    records, eligible, seen, classes = [], [], set(), {}
    def local_bytes(row, field):
        target = (path.parent / row[field]).resolve()
        require(path.parent.resolve() in target.parents and target.suffix == ".json",
                "Ledger inputs must be JSON files under the ledger directory")
        blob = target.read_bytes()
        expected = field + "_file_sha256"
        if expected in row:
            require(digest(blob) == row[expected], "Pinned file changed: " + field)
        return blob
    for row in book["cases"]:
        obs = loads(local_bytes(row,"observations"))
        require(instant(obs["reviewed_at"]) <= at, "Ledger includes future review")
        blob = local_bytes(row,"forecast")
        result = review(blob, obs)
        key = result["event_id"].strip().casefold()
        require(key and key not in seen, "Duplicate forecast under alternate canonical ID")
        seen.add(key)
        require("receipt_file_sha256" not in row or row.get("receipt"), "Missing pinned receipt")
        receipt = loads(local_bytes(row,"receipt")) if row.get("receipt") else None
        category = cohort(loads(blob), obs, receipt, result)
        classes[row["canonical_id"]] = category
        entry = (row["family"], row["canonical_id"], result)
        if category == "local_before_window":
            eligible.append(entry)
        # Preserve inventory and resolution counts. Only eligible cases contribute scores.
        else:
            result = dict(result, event=dict(result["event"], brier=None, reference_brier=None),
                          state=None, shock=dict(result["shock"],outcome=None),
                          price_comparison=dict(result["price_comparison"],status=(
                              "retrospective" if result["price_comparison"]["status"]=="retrospective"
                              else "excluded")))
        records.append((row["family"], row["canonical_id"], result))
    return dict(as_of=book["as_of"], candidates=screen(book["candidates"],at), groups=summarize(records),
                cohort_by_event=classes, locally_preregistered=len(eligible),
                forward_groups=summarize(eligible),
                interpretation="Inventory includes exclusions. Scores require locally documented pre-window registration. No independent timestamp or calibration guarantee.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger",type=Path)
    args = parser.parse_args()
    try:
        print(as_json(replay(args.ledger)),end="")
    except (ValueError,KeyError,TypeError,OSError) as exc:
        parser.exit(2, f"Ledger error: {exc}\n")

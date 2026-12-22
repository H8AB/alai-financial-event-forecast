#!/usr/bin/env python3
"""Register a new local version as an exclusive-create file. No feeds, schedulers or orders."""
import argparse
from datetime import datetime, timezone
from pathlib import Path

from event_review import as_json, digest, instant, loads, receipt_digest, require, review, validated


@validated
def freeze(source, destination):
    blob = source.read_bytes()
    f = loads(blob)
    require(f["event_definition"].strip(), "A resolvable event is required")
    stamp = datetime.now(timezone.utc)
    require(instant(f["as_of"]) <= stamp, "Cutoff is in the future")
    for name in ("shock_rule","price_rule"):
        if name in f:
            require(instant(f[name]["registered_at"]) <= instant(f["as_of"]), "Late rule")
    receipt = dict(event_id=f["event_id"], forecast_sha256=digest(blob),
                   registered_locally_at=stamp.isoformat(),
                   timing="before_window" if stamp < instant(f["window_start_inclusive"]) else "late_registration",
                   reviewed_at=stamp.isoformat(), resolution={"status":"pending","reason":"等待裁决"},evidence=[])
    receipt["receipt_version"] = 2
    receipt["receipt_sha256"] = receipt_digest(receipt)
    review(blob,receipt)
    destination.mkdir(parents=True,exist_ok=False)
    with (destination/"forecast.json").open("xb") as fp:
        fp.write(blob)
    with (destination/"pending.json").open("x",encoding="utf8") as fp:
        fp.write(as_json(receipt))
    return receipt


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source",type=Path)
    parser.add_argument("destination",type=Path)
    args=parser.parse_args()
    try:
        print(as_json(freeze(args.source,args.destination)),end="")
    except (OSError,KeyError,ValueError,TypeError,AttributeError) as exc:
        parser.exit(2, f"Registration error: {exc}\n")

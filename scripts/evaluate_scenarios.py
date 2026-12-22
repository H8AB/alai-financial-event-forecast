#!/usr/bin/env python3
"""Audit scenario-mean arithmetic; no forecasts, portfolio sizing, or orders."""
import argparse
import json
import math
from decimal import Decimal, InvalidOperation
from pathlib import Path


def strict_float(raw):
    """Do not silently turn a non-endpoint decimal into 0 or 1."""
    result = float(raw)
    if not math.isfinite(result):
        raise ValueError("Non-finite number")
    if result in (0.0, 1.0):
        try:
            if Decimal(raw) != result:
                raise ValueError("Value rounds to a probability endpoint")
        except InvalidOperation as exc:
            raise ValueError("Decimal outside supported range") from exc
    return result


def loads(blob):
    def unique(pairs):
        obj = {}
        for name, value in pairs:
            if name in obj:
                raise ValueError("Duplicate JSON key")
            obj[name] = value
        return obj

    return json.loads(blob, object_pairs_hook=unique, parse_constant=strict_float, parse_float=strict_float)


def finite(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    if not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    return float(value)


def extremum(values, lower, upper, maximize=False):
    """Exact linear objective over a simplex intersected with box bounds."""
    weights = lower.copy()
    remaining = 1.0 - sum(weights)
    for i in sorted(range(len(values)), key=lambda j: values[j], reverse=maximize):
        allocation = min(max(0.0, remaining), upper[i] - weights[i])
        weights[i] += allocation
        remaining -= allocation
    if abs(remaining) > 1e-9:
        raise ValueError("Probability bounds do not admit a distribution")
    return sum(p * v for p, v in zip(weights, values)), weights


def evaluate(data):
    if not isinstance(data, dict):
        raise ValueError("Input must be an object")
    scenarios = data.get("scenarios")
    if not isinstance(scenarios, list) or not scenarios:
        raise ValueError("scenarios must be a nonempty list")
    cost = finite(data.get("round_trip_cost", 0), "round_trip_cost")
    cash = finite(data.get("same_horizon_cash_return", 0), "same_horizon_cash_return")
    if cost < 0:
        raise ValueError("round_trip_cost cannot be negative")
    probabilities, returns, lower, upper, ids = [], [], [], [], []
    for row in scenarios:
        if not isinstance(row, dict):
            raise ValueError("Each scenario must be an object")
        name = row.get("id")
        if not isinstance(name, str) or not name or name in ids:
            raise ValueError("Scenario IDs must be unique nonempty strings")
        p = finite(row.get("probability"), f"{name}.probability")
        r = finite(row.get("gross_return"), f"{name}.gross_return")
        lo = finite(row.get("probability_lower", p), f"{name}.probability_lower")
        hi = finite(row.get("probability_upper", p), f"{name}.probability_upper")
        if not 0 <= lo <= p <= hi <= 1:
            raise ValueError(f"{name}: require 0 <= lower <= probability <= upper <= 1")
        ids.append(name)
        probabilities.append(p)
        returns.append(r)
        lower.append(lo)
        upper.append(hi)
    if abs(sum(probabilities) - 1) > 1e-9:
        raise ValueError("Scenario probabilities must sum to 1; no automatic normalization")
    if sum(lower) > 1 + 1e-9 or sum(upper) < 1 - 1e-9:
        raise ValueError("Probability bounds do not admit a distribution")
    gross = sum(p * r for p, r in zip(probabilities, returns))
    worst, worst_weights = extremum(returns, lower, upper)
    best, best_weights = extremum(returns, lower, upper, maximize=True)
    return {
        "unit": "fraction_of_allocated_capital_over_input_horizon_not_annualized",
        "label": data.get("label", "scenario arithmetic"),
        "expected_gross_return": gross,
        "expected_net_return": gross - cost,
        "expected_net_excess_over_cash": gross - cost - cash,
        "probability_only_worst_net_return": worst - cost,
        "probability_only_best_net_return": best - cost,
        "probability_only_worst_net_excess_over_cash": worst - cost - cash,
        "worst_distribution": dict(zip(ids, worst_weights)),
        "best_distribution": dict(zip(ids, best_weights)),
        "worst_listed_scenario_mean_net_return": min(returns) - cost,
        "limitations": [
            "Scenario labels must be mutually exclusive and exhaustive; code cannot verify semantics.",
            "Returns are fixed inputs or conditional means; no loss probability, VaR, ES or true maximum loss is inferred.",
            "Robust bounds vary probabilities only; return, cost, path and omitted-state uncertainty are not covered.",
            "Costs are deducted once and must not already be included in gross_return.",
            "No position sizing, leverage constraints, instrument validation, live data or trade execution."
        ]
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    args = parser.parse_args()
    try:
        result = evaluate(loads(args.input.read_bytes()))
    except (OSError, ValueError, TypeError) as exc:
        parser.exit(2, f"Input error: {exc}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()

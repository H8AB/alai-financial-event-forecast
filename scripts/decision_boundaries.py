#!/usr/bin/env python3
"""Four-state conditional arithmetic, not a market forecast or entry signal.

S0=no event/no shock; S1=event/no shock; S2=event/shock; S3=no event/shock.
CLI inputs use fractions, not percentage points. Terminal values are fixed when
entry_shift changes; costs and cash returns are fractions of new invested capital.
"""
import argparse
import json
import math
from pathlib import Path
from evaluate_scenarios import evaluate, finite, loads, strict_float


def probability(value, field):
    result = finite(value, field)
    if not 0 <= result <= 1:
        raise ValueError(f"{field} must be in [0,1]")
    return result


def validate_baseline(data):
    if not isinstance(data, dict) or not isinstance(data.get('scenarios'), list):
        raise ValueError("Expected object with scenarios")
    rows = data['scenarios']
    if any(not isinstance(x, dict) for x in rows) or [x['id'] for x in rows] != ['S0', 'S1', 'S2', 'S3']:
        raise ValueError('Scenario order and meanings must be S0,S1,S2,S3 as documented')
    for row, flags in zip(rows, [(False, False), (True, False), (True, True), (False, True)]):
        if 'event' in row or 'shock' in row:
            if row.get('event') is not flags[0] or row.get('shock') is not flags[1]:
                raise ValueError(f"{row['id']} contradicts its event/shock flags")
    evaluate({'scenarios': [dict(row, gross_return=0) for row in rows]})
    weights = [row['probability'] for row in rows]
    e = weights[1] + weights[2]
    other = weights[0] + weights[3]
    # Conditional probabilities on empty branches are undefined.
    if other == 0:
        e = 1.0
    elif e >= 1:
        raise ValueError('Non-event branch conflicts with unit event probability')
    d = weights[2]/e if e > 0 else None
    n = weights[3]/other if other > 0 else None
    for field, implied in [('event_probability', e), ('shock_probability', weights[2]+weights[3]),
                           ('shock_given_event', d), ('shock_given_no_event', n)]:
        if field not in data:
            continue
        value = probability(data[field], field)
        if implied is None or abs(value-implied) > 1e-9 or (
                (value in (0,1) or implied in (0,1)) and value != implied):
            raise ValueError(f"{field} disagrees with scenario weights")
    if 'trigger_tree' in data:
        tree = data['trigger_tree']
        t, yes, no = (probability(tree[k], k) for k in
                      ('trigger_probability', 'event_given_trigger', 'event_given_no_trigger'))
        if abs(t*yes + (1-t)*no - e) > 1e-9:
            raise ValueError('trigger_tree disagrees with S1 + S2')
    if 'event_probability_sensitivity' in data:
        lo, hi = data['event_probability_sensitivity']
        if not probability(lo, 'low') <= e <= probability(hi, 'high'):
            raise ValueError('Sensitivity interval excludes baseline')
    if not isinstance(data.get('instruments'), list) or not data['instruments']:
        raise ValueError('Missing instruments')
    seen = set()
    for instrument in data['instruments']:
        name = instrument['ticker']
        if not isinstance(name, str) or not name.strip() or name != name.strip() or name.casefold() in seen:
            raise ValueError('Unique, nonempty tickers required. Use market-qualified IDs for cross-listings.')
        seen.add(name.casefold())
    return e, d, n


def analyze(data, strike=None, supply=None, entry_shift=0, no_supply=None):
    rows = data['scenarios']
    e, baseline_d, baseline_n = validate_baseline(data)
    p = e if strike is None else finite(strike, 'strike')
    d = baseline_d if supply is None else probability(supply, 'supply')
    n = baseline_n if no_supply is None else probability(no_supply, 'shock_given_no_event')
    shift = finite(entry_shift, 'entry_shift')
    cash = finite(data.get('same_horizon_cash_return', 0), 'cash')
    if not 0 <= p <= 1 or shift <= -1:
        raise ValueError('Probabilities must be in [0,1] and entry_shift must exceed -1')
    if (p > 0 and d is None) or (p < 1 and n is None):
        raise ValueError('Activating an empty branch requires an explicit conditional assumption')
    selected = [(1-p)*(1-n) if p < 1 else 0, p*(1-d) if p else 0,
                p*d if p else 0, (1-p)*n if p < 1 else 0]
    result = {'parameters': {'event': p, 'shock_given_event': d,
              'shock_given_no_event': n, 'entry_shift': shift},
              'scenario_probabilities': selected, 'instruments': {}}
    for instrument in data['instruments']:
        raw = instrument['returns']
        if not isinstance(raw, list) or len(raw) != 4:
            raise ValueError('Each instrument requires four conditional means')
        transformed = [(1+finite(r, 'return'))/(1+shift)-1 for r in raw]
        cost = finite(instrument['round_trip_cost'], 'cost')
        # Validate original bounds and compute a fixed-baseline stress comparator.
        stress = evaluate({'scenarios': [{**row, 'gross_return': transformed[i]}
                  for i, row in enumerate(rows)], 'round_trip_cost': cost,
                  'same_horizon_cash_return': cash})
        yes = None if d is None else (1-d)*transformed[1] + d*transformed[2]
        no = None if n is None else (1-n)*transformed[0] + n*transformed[3]
        slope = None if no is None or yes is None else yes-no
        zero = None if slope is None or math.isclose(slope, 0, abs_tol=1e-12) else (cost+cash-no)/slope
        net = sum(a*b for a,b in zip(selected, transformed))-cost
        result['instruments'][instrument['ticker']] = {
            'conditional_returns_after_entry_shift': transformed,
            'net_expected_return': net,
            'net_excess_over_cash': net-cash,
            'break_even_probability': zero,
            'break_even_in_unit_interval': zero is not None and 0 <= zero <= 1,
            'net_return_slope_per_unit_probability': slope,
            'original_probability_box_worst_net_return': stress['probability_only_worst_net_return'],
            'original_probability_box_worst_weights': stress['worst_distribution']}
    result['limitations'] = [
        'Fixed hypothetical terminal values, costs and cash return; no parameter calibration.',
        'Break-even probability is algebraic, not an actionable trade trigger.',
        'Original probability box is a comparator; it is not rebuilt around slider parameters.',
        'No portfolio risk, forecast resolution, live pricing or execution.']
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path)
    parser.add_argument('--strike', type=strict_float)
    parser.add_argument('--supply', type=strict_float)
    parser.add_argument('--shock-without-event', type=strict_float)
    parser.add_argument('--entry-shift', type=strict_float, default=0)
    args = parser.parse_args()
    try:
        output = analyze(loads(args.input.read_bytes()), args.strike, args.supply, args.entry_shift,
                         args.shock_without_event)
        print(json.dumps(output, ensure_ascii=False, indent=2, allow_nan=False))
    except (ValueError, KeyError, TypeError, OSError) as error:
        parser.exit(2, f'Input error: {error}\n')

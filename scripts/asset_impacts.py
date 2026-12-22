"""Asset-level stress envelopes and optional, explicitly parameterized product mapping."""
from evaluate_scenarios import finite
from decision_boundaries import validate_baseline


def envelopes(forecast, mapping):
    if mapping["event_id"] != forecast["event_id"] or mapping["basis"] != "hypothetical_pressure_endpoints":
        raise ValueError("Asset map provenance mismatch")
    _, d, n = validate_baseline(forecast)
    weights = [row["probability"] for row in forecast["scenarios"]]
    output = {}
    for row in mapping["assets"]:
        name, ranges = row["asset"], row["ranges"]
        if name in output or row["unit"] not in ("bp", "%") or len(ranges) != 4:
            raise ValueError("Duplicate asset, invalid unit, or wrong state count")
        for low, high in ranges:
            if finite(low, name) > finite(high, name):
                raise ValueError("Reversed stress endpoints")
        def mix(w):
            return [sum(a*r[k] for a,r in zip(w,ranges)) for k in (0,1)]
        output[name] = dict(unit=row["unit"], given_event=None if d is None else mix([0,1-d,d,0]),
                            without_event=None if n is None else mix([1-n,0,0,n]), weighted=mix(weights))
    return output


def map_product(rule):
    """Convert four factor moves to product returns. All charges here exclude trading cost.
    No imputation of missing carry, exposure, FX, or tracking effects.
    """
    if not rule["source"] or not rule["as_of"] or rule["kind"] not in ("hypothesis", "estimate"):
        raise ValueError("Product mapping requires dated provenance and evidence type")
    def vector(name):
        v = rule[name]
        if len(v) != 4:
            raise ValueError("Supply four states for " + name)
        return [finite(x, name) for x in v]
    fx, carry = vector("fx_return"), vector("carry_net_of_expenses")
    if rule["model"] == "duration":
        dy = [x/10000 for x in vector("yield_change_bp")]
        duration, convexity = finite(rule["duration"], "duration"), finite(rule["convexity"], "convexity")
        local = [-duration*y + 0.5*convexity*y*y for y in dy]
    elif rule["model"] == "factor":
        # The factor must be the correct contract, index or underlying, never a stress midpoint.
        local = [finite(rule["beta"], "beta")*x for x in vector("factor_return")]
    else:
        raise ValueError("Unsupported product model")
    return [(1+r+c)*(1+f)-1 for r,c,f in zip(local,carry,fx)]

"""Run with python3 -B -m unittest discover -s tests."""
import copy
import json
from pathlib import Path
import sys
import unittest
from tempfile import TemporaryDirectory

ENGINE = Path(__file__).resolve().parents[1]
ROOT = ENGINE.parent
sys.path.insert(0,str(ENGINE/"scripts"))
from asset_impacts import map_product
from decision_boundaries import analyze
from event_review import as_json, digest, instant, read, review, transmission
from research_log import screen, summarize
from freeze import freeze


def example():
    """Synthetic quantities, no real instruments."""
    cutoff = "2025-01-01T00:00:00+00:00"
    start = "2025-01-02T00:00:00+00:00"
    end = "2025-01-04T00:00:00+00:00"
    last = "2025-01-05T00:00:00+00:00"
    dates = ["2025-01-02","2025-01-03"]
    lookup = dict(metric="loss",unit="units/day",baseline="previous week",source="synthetic")
    protocol = dict(dates=dates,benchmark="TEST-B",currency="USD",field="unadjusted_close",
                    timezone="UTC",universe=["TEST-A","TEST-B"])
    data = dict(event_id="SYNTHETIC",event_probability=.25,reference_probability=.5,as_of=cutoff,
        window_start_inclusive=start, window_end_exclusive=end,
        trigger_tree=dict(trigger_probability=.2,event_given_trigger=.65,event_given_no_trigger=.15),
        scenarios=[dict(id="S"+str(i), probability=p, probability_lower=0, probability_upper=1)
                   for i,p in enumerate([.65,.15,.10,.10])],
        instruments=[dict(ticker="TEST-A",returns=[-.06,.04,.18,.12],round_trip_cost=.004)],
        price_rule=dict(**protocol,registered_at=cutoff,first_close="2025-01-02T16:00:00+00:00",
                        last_close="2025-01-03T16:00:00+00:00",paper_long=["TEST-A"]),
        shock_rule=dict(**lookup,registered_at=cutoff,minimum_loss=10,consecutive_days=2,dates=dates))
    obs = dict(event_id="SYNTHETIC",reviewed_at=last,
        evidence=[dict(id=k,cluster=k,url="synthetic:"+k,published="2025-01-04",available_at=end,
                       supports="yes",verified=True) for k in ("one","two")],
        resolution=dict(status="yes",reason="test fixture",reviewer="test",evidence_ids=["one","two"],
                        occurred_at=start,definition_matched=True),
        shock_observations=dict(**lookup,available_at=end,loss=dict(zip(dates,[10,11]))),
        prices=dict(**protocol,basis="preregistered",available_at=end,series={
            "TEST-A":dict(values=[100,120],sources=["test"],unit="USD"),
            "TEST-B":dict(values=[100,103],sources=["test"],unit="USD")}))
    obs["forecast_sha256"] = digest(as_json(data).encode())
    return data,copy.deepcopy(obs)


class Checks(unittest.TestCase):
    def setUp(self):
        self.f,self.o=example()

    def run_case(self):
        blob=as_json(self.f).encode()
        self.o["forecast_sha256"]=digest(blob)
        return review(blob,self.o)

    def test_registration_is_exclusive(self):
        source=ENGINE/"assets/synthetic-forecast.json"
        with TemporaryDirectory() as tmp:
            folder=Path(tmp)/"v1"
            r=freeze(source,folder)
            self.assertEqual(r["timing"],"late_registration")
            self.assertEqual(source.read_bytes(),(folder/"forecast.json").read_bytes())
            self.assertIsNone(review(source.read_bytes(),read(folder/"pending.json"))["event"]["brier"])
            with self.assertRaises(FileExistsError):freeze(source,folder)

    def test_fixture_replay(self):
        r=review((ENGINE/"assets/synthetic-forecast.json").read_bytes(),
                 read(ENGINE/"assets/synthetic-observations.json"))
        self.assertEqual(r["state"],"S2")

    def test_event_score_and_product(self):
        r=self.run_case()
        self.assertEqual(r["state"],"S2")
        self.assertEqual(r["event"]["brier"],.5625)
        self.assertEqual(r["event"]["reference_brier"],.25)
        row=r["price_comparison"]["rows"]["TEST-A"]
        for k,v in dict(change=.20,vs_benchmark=.17,conditional_gap=.02,gross_gap=.203,paper_net=.196).items():
            self.assertAlmostEqual(row[k],v)
        self.assertIsNone(r["realized_strategy_return"])

    def test_negative_requires_coverage(self):
        self.o["resolution"].update(status="no",coverage_from=self.f["window_start_inclusive"],
                                   coverage_to="2025-01-03T23:59:59+00:00")
        for x in self.o["evidence"]:x["supports"]="no"
        with self.assertRaises(ValueError):self.run_case()
        self.o["resolution"]["coverage_to"]=self.f["window_end_exclusive"]
        r=self.run_case()
        self.assertEqual(r["event"]["brier"],.0625)
        self.assertEqual(r["state"],"S3")

    def test_stale_digest_and_wrong_case(self):
        self.f["as_of"]="2024-12-31T00:00:00Z"
        with self.assertRaises(ValueError):review(as_json(self.f).encode(),self.o)
        self.o["event_id"]="OTHER"
        with self.assertRaises(ValueError):self.run_case()

    def test_end_is_exclusive(self):
        self.o["resolution"]["occurred_at"]=self.f["window_end_exclusive"]
        with self.assertRaises(ValueError):self.run_case()

    def test_unresolved_is_not_no(self):
        for label in ("disputed","pending"):
            self.o["resolution"]={"status":label,"reason":"unknown"}
            r=self.run_case()
            self.assertIsNone(r["event"]["brier"])
            self.assertIsNone(r["state"])
            self.assertIsNone(r["price_comparison"]["rows"]["TEST-A"]["conditional_gap"])

    def test_conflicting_evidence(self):
        self.o["evidence"].append(dict(self.o["evidence"][1],id="three",supports="no"))
        with self.assertRaises(ValueError):self.run_case()

    def test_same_source(self):
        self.o["evidence"][1]["cluster"]="ONE "
        with self.assertRaises(ValueError):self.run_case()

    def test_future_data(self):
        self.f["evidence"]=[{"available_at":self.f["window_start_inclusive"]}]
        with self.assertRaises(ValueError):self.run_case()
        self.f.pop("evidence")
        self.o["evidence"][1]["available_at"]="2026-01-01T00:00:00Z"
        with self.assertRaises(ValueError):self.run_case()

    def test_inconsistent_forecast(self):
        for k,v in [("event_probability",.9),("shock_probability",.7),("shock_given_event",.8)]:
            with self.assertRaises(ValueError):analyze(dict(self.f,**{k:v}))
        self.f["trigger_tree"]["event_given_trigger"]=.8
        with self.assertRaises(ValueError):analyze(self.f)

    def test_flags_and_order(self):
        self.f["scenarios"][0]["event"]=True
        with self.assertRaises(ValueError):analyze(self.f)
        self.f["scenarios"].reverse()
        with self.assertRaises(ValueError):analyze(self.f)

    def test_ticker_collisions(self):
        for name in ["TEST-A","test-a","", "  "]:
            other=dict(self.f["instruments"][0],ticker=name)
            with self.assertRaises(ValueError):analyze(dict(self.f,instruments=self.f["instruments"]+[other]))

    def test_invalid_values(self):
        for inputs in [dict(strike=1.1),dict(supply=-.1),dict(no_supply=True),dict(entry_shift=-1),
                       dict(entry_shift=float("nan"))]:
            with self.assertRaises(ValueError):analyze(self.f,**inputs)
        self.f["scenarios"][0]["probability"]=.4
        with self.assertRaises(ValueError):analyze(self.f)

    def test_slider_corners(self):
        for p in [0,.01,.5,1]:
            for d in [0,.4,1]:
                for n in [0,.2,1]:
                    r=transmission(self.f,strike=p,supply=d,no_supply=n)
                    self.assertAlmostEqual(sum(r["scenario_probabilities"]),1)
                    self.assertAlmostEqual(r["shock_probability"],p*d+(1-p)*n)
                    x=r["instruments"]["TEST-A"]
                    self.assertAlmostEqual(sum(x["gross_contributions"])-.004,x["net_expected_return"])
                    self.assertAlmostEqual(x["original_probability_box_worst_net_return"],-.064)
                    if p==0:self.assertIsNone(x["shock_given_event_zero"])

    def test_cash_and_zero(self):
        r=transmission(self.f)["instruments"]["TEST-A"]
        self.assertAlmostEqual(r["shock_given_event_zero"],.6)
        self.f["same_horizon_cash_return"]=.001
        p=analyze(self.f)["instruments"]["TEST-A"]["break_even_probability"]
        self.assertAlmostEqual(p,.041/.132)
        self.assertAlmostEqual(analyze(self.f,strike=p)["instruments"]["TEST-A"]["net_excess_over_cash"],0)
        self.f["instruments"][0]["returns"]=[.06]*4
        self.assertIsNone(analyze(self.f)["instruments"]["TEST-A"]["break_even_probability"])

    def test_supply_no_backfill(self):
        self.f.pop("shock_rule")
        self.assertIsNone(self.run_case()["shock"]["brier"])
        self.o.pop("prices")
        self.assertEqual(self.run_case()["price_comparison"]["status"],"missing")

    def test_supply_missing_and_threshold(self):
        self.o["shock_observations"]["loss"]["2025-01-02"]=9.99
        self.assertEqual(self.run_case()["state"],"S1")
        self.o["shock_observations"]["loss"].pop("2025-01-02")
        self.assertIsNone(self.run_case()["state"])

    def test_bad_prices(self):
        for k,v in [("values",[100]),("values",[100,0]),("unit","EUR"),("timezone","Asia/Shanghai")]:
            self.o=example()[1]
            self.o["prices"]["series"]["TEST-A"][k]=v
            with self.assertRaises(ValueError):self.run_case()

    def test_retrospective_prices_not_scored(self):
        self.o["prices"]["basis"]="retrospective"
        row=self.run_case()["price_comparison"]["rows"]["TEST-A"]
        self.assertIsNone(row["paper_net"])
        self.assertIsNone(row["conditional_gap"])

    def test_factor_and_duration(self):
        rule=dict(source="test",kind="hypothesis",as_of=self.f["as_of"],model="duration",
                  duration=5,convexity=30,yield_change_bp=[100]*4,fx_return=[.1]*4,carry_net_of_expenses=[0]*4)
        self.assertAlmostEqual(map_product(rule)[0],(1-.05+.0015)*1.1-1)
        rule.update(model="factor",beta=1,factor_return=[.01]*4)
        self.assertAlmostEqual(map_product(rule)[1],.111)
        self.f["instruments"][0]["mapping"]=rule
        with self.assertRaises(ValueError):self.run_case()
        self.f["instruments"][0]["returns"]=map_product(rule)
        self.assertEqual(self.run_case()["forecasts"]["instruments"]["TEST-A"]["return_basis"],"hypothesis")

    def test_candidate_filter(self):
        row=dict(candidate_id="one",available_at=self.f["as_of"],window_end=self.f["window_end_exclusive"],
            source="synthetic",priority="normal",next_check=self.f["as_of"],definition="test",
            transmission="test",next_evidence="test")
        queue=screen([row,dict(row,candidate_id="two",definition=""),dict(row,candidate_id="three",
            available_at=self.f["window_start_inclusive"])],instant(self.f["as_of"]))
        self.assertEqual([r["reason"] for r in queue],["eligible","missing_definition"])

    def test_ledger_unit_of_analysis(self):
        record=("test","id",self.run_case())
        with self.assertRaises(ValueError):summarize([record,record])
        self.o["resolution"]={"status":"pending","reason":"test"}
        group=summarize([record,("test","id2",self.run_case())])["test"]
        self.assertEqual((group["registered"],group["scored"],group["paired_n"]),(2,1,1))
        self.assertAlmostEqual(group["brier_minus_reference"],.3125)



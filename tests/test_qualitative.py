"""Synthetic registration and adjudication checks. No outside data or real cases."""
import copy
from datetime import datetime
from pathlib import Path
import subprocess
import sys
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "scripts"))
from event_review import as_json, digest, read, review, transmission
from asset_impacts import envelopes

CUT = "2025-01-01T00:00:00Z"
STAMP = "2025-01-01T12:00:00+00:00"
START = "2025-01-02T00:00:00Z"
END = "2025-01-04T00:00:00Z"
CHECK = "2025-01-05T00:00:00Z"


class CoverageChecks(unittest.TestCase):
    def test_timing(self):
        from event_review import coverage
        on_time = coverage(1, 12, 13, 8, 14)
        self.assertEqual(on_time["first_day_needing_supply"], 13)
        self.assertIsNone(on_time["gap_inclusive"])
        late = coverage(1, 12, 14, 8, 14)
        self.assertEqual(late["gap_inclusive"], [13, 13])
        self.assertEqual(late["actual_production_effect"], "unknown")
        self.assertEqual(coverage(5, 12, 20, 8, 14)["uncovered_days_before_arrival"], 0)

    def test_bounds(self):
        from event_review import coverage
        for bad in [(1,-1,13,8,14),(1,12,13,14,8),(5,12,4,8,14),(1,True,14,8,14),(9,0,13,8,14)]:
            with self.assertRaises(ValueError):
                coverage(*bad)
        for days in range(18):
            for ready in range(1,20):
                expected = [d for d in range(8,15) if days < d < ready]
                out = coverage(1, days, ready, 8, 14)
                self.assertEqual(out["uncovered_days_before_arrival"], len(expected))
                self.assertEqual(out["gap_inclusive"], [expected[0],expected[-1]] if expected else None)


def note(key="case-1"):
    return dict(event_id=key, forecast_type="qualitative", sample_origin="prospective",
                as_of=CUT, window_start_inclusive=START, window_end_exclusive=END,
                event_definition="Test release in window", question="Will the test release happen?",
                direction="unknown", view="Both paths remain possible", event_probability=None,
                probability_reason="No estimate", unknowns=["Timing"], change_trigger="New notice",
                resolution_rule=dict(source="synthetic:notice", yes="Issued", no="None over window",
                                     unresolved="Missing reports"),
                evidence=[dict(id="A", cluster="one", url="synthetic:plan", source="test",
                               published_at=None, available_at=CUT, retrieved_at=CUT, finding="Proposed")],
                rationale=[dict(statement="The plan is conditional", sources=["A"])],
                paths=[dict(issued=True, interpretation="May be delayed in practice"),
                       dict(issued=False, interpretation="Alternatives possible")])


def number(p):
    return dict(event_id="case-2", forecast_type="quantitative", sample_origin="prospective",
                as_of=CUT, window_start_inclusive=START, window_end_exclusive=END,
                event_definition="Synthetic announcement", evidence=note()["evidence"],
                event_probability=p, reference_probability=0,
                scenarios=[dict(id="S"+str(i), probability=w)
                           for i,w in enumerate((1-p, p, 0, 0))],
                instruments=[dict(ticker="TEST", returns=[0,0,0,0], round_trip_cost=0)])


def observation(f, status="pending"):
    r = dict(event_id=f["event_id"], forecast_sha256=digest(as_json(f).encode()),
             reviewed_at=CHECK, resolution=dict(status=status, reason="Synthetic review"), evidence=[])
    if status in ("yes", "no"):
        r["resolution"].update(reviewer="test", evidence_ids=["a","b"], outcome=int(status=="yes"))
        if status == "yes":
            r["resolution"].update(occurred_at=START, definition_matched=True)
        else:
            r["resolution"].update(coverage_from=START, coverage_to=END)
        r["evidence"] = [dict(id=k, cluster=k, url="synthetic:"+k, supports=status,
                              published="2025-01-04", available_at=END, verified=True) for k in ("a","b")]
    return r


def run_review(f, obs):
    return review(as_json(f).encode(), obs)


class Adjudication(unittest.TestCase):
    def setUp(self):
        self.f = note()

    def test_pending_and_disputed_have_no_outcome_before_or_after_close(self):
        for status in ("pending","disputed"):
            for when in (STAMP, END, CHECK):
                with self.subTest(status=status, when=when):
                    obs = dict(observation(self.f, status), reviewed_at=when)
                    event = run_review(self.f, obs)["event"]
                    self.assertEqual(event["status"], status)
                    for key in ("outcome","probability","brier","reference_brier"):
                        self.assertIsNone(event[key])

    def test_yes_and_no_at_close_are_unscored(self):
        for status, outcome in (("yes",1), ("no",0)):
            with self.subTest(status=status):
                obs = dict(observation(self.f, status), reviewed_at=END)
                r = run_review(self.f, obs)
                self.assertEqual(r["event"]["outcome"], outcome)
                self.assertIs(type(r["event"]["outcome"]), int)
                for field in ("probability", "brier", "reference_brier"):
                    self.assertIsNone(r["event"][field])
                self.assertEqual(r["score_scope"], "qualitative_unscored")
                self.assertIsNone(r["state"])
                self.assertIsNone(r["forecasts"])
                self.assertIsNone(r["shock"]["brier"])
                self.assertIsNone(r["realized_strategy_return"])

    def test_early_resolution_and_exclusive_end(self):
        for status in ("yes","no"):
            obs = dict(observation(self.f,status), reviewed_at="2025-01-03T23:59:59Z")
            if status == "yes":
                for item in obs["evidence"]:
                    item.update(published="2025-01-02", available_at=START)
            with self.assertRaises(ValueError):
                run_review(self.f,obs)
        for value in (CUT, END):
            obs = observation(self.f,"yes")
            obs["resolution"]["occurred_at"] = value
            with self.assertRaises(ValueError):
                run_review(self.f, obs)

    def test_no_needs_entire_window(self):
        for key, value in (("coverage_from",END), ("coverage_to",START), ("coverage_to","2025-01-06T00:00:00Z")):
            obs = observation(self.f, "no")
            obs["resolution"][key] = value
            with self.assertRaises(ValueError):
                run_review(self.f, obs)

    def test_only_verified_independent_nonconflicting_evidence(self):
        for change in (dict(verified=False), dict(cluster=" A "), dict(url="synthetic:a"),
                       dict(available_at=CUT), dict(published_at=CHECK), dict(id="a"),
                       dict(supports="no"),dict(available_at="2025-01-06T00:00:00Z")):
            with self.subTest(change=change):
                obs = observation(self.f,"yes")
                obs["evidence"][1].update(change)
                with self.assertRaises(ValueError):
                    run_review(self.f,obs)
        obs = observation(self.f,"yes")
        obs["resolution"]["evidence_ids"].append("a")
        with self.assertRaises(ValueError):
            run_review(self.f,obs)

    def test_no_partial_or_injected_result(self):
        for status,outcome in (("pending",0),("disputed",1),("yes",False),("no",1)):
            obs = observation(self.f,status)
            obs["resolution"]["outcome"] = outcome
            with self.assertRaises(ValueError):
                run_review(self.f, obs)
        for field in ("event_probability","brier","prices","shock_observations"):
            with self.assertRaises(ValueError):
                run_review(self.f,dict(observation(self.f),**{field:0}))
        for field in ("brier","probability","reference_probability"):
            obs = observation(self.f,"no")
            obs["resolution"][field] = 0
            with self.assertRaises(ValueError):
                run_review(self.f,obs)

    def test_digest_and_case_binding(self):
        obs = observation(self.f)
        with self.assertRaises(ValueError):
            run_review(dict(self.f, view="Changed"), obs)
        with self.assertRaises(ValueError):
            run_review(self.f, dict(obs, event_id="different"))

    def test_unavailable_observations_do_not_sneak_into_pending(self):
        obs = observation(self.f,"yes")
        obs["resolution"] = dict(status="pending", reason="not yet")
        obs["evidence"][0]["available_at"] = "2025-01-06T00:00:00Z"
        with self.assertRaises(ValueError):
            run_review(self.f,obs)

    def test_unknown_reference_not_replaced_with_zero(self):
        f = number(.25)
        del f["reference_probability"]
        event = run_review(f,observation(f,"no"))["event"]
        self.assertIsNone(event["reference_brier"])
        self.assertEqual(event["brier"], .0625)

    def test_real_probability_endpoints_score_zero_or_one(self):
        for p in (0,1):
            for status,y in (("no",0),("yes",1)):
                with self.subTest(p=p,status=status):
                    f = number(p)
                    r = run_review(f,observation(f,status))
                    self.assertEqual(r["event"]["probability"],p)
                    self.assertEqual(r["event"]["brier"],(p-y)**2)
                    self.assertEqual(r["event"]["reference_brier"],y**2)
                    self.assertEqual(r["forecasts"]["scenario_probabilities"],[1-p,p,0,0])
                    self.assertEqual(r["forecasts"]["instruments"]["TEST"]["net_expected_return"],0)
                    self.assertIsNone(r["forecasts"]["no_event_share_of_shocks"])

    def test_zero_mass_conditionals_remain_unknown(self):
        for p,field,override,mean in ((0,"shock_given_event","supply","gross_given_event"),
                                      (1,"shock_given_no_event","no_supply","gross_without_event")):
            f = number(p)
            result = transmission(f)
            self.assertIsNone(result["parameters"][field])
            self.assertIsNone(result["instruments"]["TEST"][mean])
            self.assertIsNone(result["instruments"]["TEST"]["break_even_probability"])
            with self.assertRaises(ValueError):
                transmission(f,strike=.5)
            self.assertEqual(transmission(f,strike=.5,**{override:0})["scenario_probabilities"],[.5,.5,0,0])

    def test_nonzero_branch_cannot_round_away_to_zero(self):
        f = dict(number(1e-11), event_probability=0)
        with self.assertRaises(ValueError):
            run_review(f,observation(f))

    def test_asset_ranges_keep_undefined_conditions_empty(self):
        for p in (0,1):
            f = number(p)
            mapping = dict(event_id=f["event_id"], basis="hypothetical_pressure_endpoints",
                           assets=[dict(asset="test",unit="%",ranges=[[0,0],[1,2],[3,4],[5,6]])])
            row = envelopes(f,mapping)["test"]
            expected = [1,2] if p else [0,0]
            self.assertEqual(row["weighted"],expected)
            self.assertEqual(row["given_event" if p else "without_event"],expected)
            self.assertIsNone(row["without_event" if p else "given_event"])

    def test_numeric_cli_cannot_round_extreme_input_to_zero(self):
        scripts = Path(sys.modules["event_review"].__file__).parent
        with TemporaryDirectory() as folder:
            path = Path(folder)/"tiny.json"
            path.write_text(as_json(number(0)))
            cmd = [sys.executable,"-B",scripts/"decision_boundaries.py",path,"--strike"]
            self.assertEqual(subprocess.run(cmd+["0"],capture_output=True).returncode,0)
            self.assertEqual(subprocess.run(cmd+["1e-999"],capture_output=True).returncode,2)
            path.write_text(as_json(number(0)).replace('"event_probability": 0,','"event_probability": 1e-999,'))
            self.assertEqual(subprocess.run(cmd[:-1],capture_output=True).returncode,2)

    def test_predeclared_review_time_and_late_retrieval(self):
        f = dict(self.f,review_after=CHECK)
        obs = observation(f,"yes")
        self.assertEqual(run_review(f,obs)["event"]["outcome"],1)
        with self.assertRaises(ValueError):
            run_review(f,dict(obs,reviewed_at=END))
        obs["evidence"][0]["retrieved_at"] = "2025-01-05T01:00:00Z"
        with self.assertRaises(ValueError):
            run_review(f,obs)

    def test_missing_resolution_fields_do_not_become_no(self):
        for status in ("yes","no"):
            for field in set(observation(self.f,status)["resolution"]) - {"outcome"}:
                with self.subTest(status=status,field=field):
                    obs = observation(self.f,status)
                    del obs["resolution"][field]
                    with self.assertRaises(ValueError):
                        run_review(self.f,obs)

    def test_old_receipt_cannot_be_resolved_in_place(self):
        obs = dict(observation(self.f,"yes"),registered_locally_at=STAMP,timing="before_window")
        with self.assertRaises(ValueError):
            run_review(self.f,obs)

    def test_occurrence_and_reviewer_are_not_optional(self):
        for change in (dict(occurred_at=CUT),dict(reviewer="   "),dict(definition_matched=1),
                       dict(evidence_ids=["a","missing"])):
            obs = observation(self.f,"yes")
            obs["resolution"].update(change)
            with self.assertRaises(ValueError):
                run_review(self.f,obs)


class Registration(unittest.TestCase):
    def setUp(self):
        from freeze import freeze
        from research_log import replay
        self.freeze = freeze
        self.replay = replay
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.book = dict(as_of=CHECK, cases=[], candidates=[])

    def save(self, name, data):
        path = self.root/name
        path.write_text(as_json(data), encoding="utf8")
        return path

    def register(self, data, folder="v1", stamp=STAMP):
        source = self.save("input.json", data)
        with patch("freeze.datetime") as clock:
            clock.now.return_value = datetime.fromisoformat(stamp)
            receipt = self.freeze(source,self.root/folder)
        self.book["cases"].append(dict(family="test",canonical_id=folder,
            forecast=folder+"/forecast.json",receipt=folder+"/pending.json", observations=folder+"/pending.json"))
        return receipt

    def inventory(self):
        return self.replay(self.save("book.json", self.book))

    def resolve(self,f,status,folder="v1"):
        obs = observation(f,status)
        name = folder+"/observations.json"
        self.save(name,obs)
        self.book["cases"][-1]["observations"] = name

    def rejects(self,data):
        with self.assertRaises(ValueError):
            self.register(data)
        self.assertFalse((self.root/"v1").exists())

    def test_freeze_null_and_read_only_replay(self):
        f = note()
        receipt = self.register(f)
        self.assertEqual(receipt["timing"],"before_window")
        files = [self.root/"v1"/name for name in ("forecast.json","pending.json")]
        before = [p.read_bytes() for p in files]
        self.assertEqual(before[0], as_json(f).encode())
        self.assertEqual(receipt["forecast_sha256"], digest(before[0]))
        self.assertIsNone(review(before[0],read(files[1]))["event"]["probability"])
        for status in ("pending","disputed","yes","no"):
            with self.subTest(status=status):
                if status != "pending":
                    self.resolve(f,status)
                book = self.inventory()
                group = book["groups"]["test"]
                self.assertEqual(book["cohort_by_event"]["v1"],"qualitative_before_window")
                self.assertEqual(group["status_counts"],{status:1})
                self.assertEqual((group["registered"],group["scored"],group["paired_n"]),(1,0,0))
                self.assertIsNone(group["brier"])
                self.assertIsNone(group["brier_minus_reference"])
                self.assertEqual(group["bins"],[])
                self.assertEqual(book["forward_groups"],{})
                self.assertEqual(book["locally_preregistered"],0)
        self.assertEqual(before,[p.read_bytes() for p in files])

    def test_mixed_ledger_preserves_true_zeros_without_dilution(self):
        f = note()
        self.register(f)
        self.resolve(f,"no")
        q = number(0)
        self.register(q,"v2")
        self.resolve(q,"no","v2")
        b = self.inventory()
        group = b["groups"]["test"]
        self.assertEqual((group["registered"],group["scored"],group["paired_n"]),(2,1,1))
        self.assertEqual(group["brier"],0)
        self.assertEqual(group["brier_minus_reference"],0)
        self.assertEqual(group["bins"],[dict(lower=0,upper=.2,n=1,forecast=0,frequency=0)])
        self.assertEqual(b["locally_preregistered"],1)
        self.assertEqual(b["forward_groups"]["test"]["registered"],1)

    def test_unknown_and_zero_not_scored_before_decision(self):
        self.register(note())
        self.register(number(0),"v2")
        group = self.inventory()["groups"]["test"]
        self.assertEqual((group["registered"],group["scored"]),(2,0))
        self.assertIsNone(group["brier"])

    def test_required_fields(self):
        for field in set(note()) - {"sample_origin"}:
            with self.subTest(field=field):
                f = note()
                del f[field]
                self.rejects(f)
        for value in ("", "   ",False,None,[]):
            self.rejects(dict(note(),event_id=value))

    def test_nested_required_fields(self):
        for section in ("resolution_rule","evidence","rationale","paths"):
            fields = note()[section] if section=="resolution_rule" else note()[section][0]
            for field in fields:
                if field in ("published_at","issued"):
                    continue
                with self.subTest(section=section,field=field):
                    f = note()
                    row = f[section] if section=="resolution_rule" else f[section][0]
                    del row[field]
                    self.rejects(f)

    def test_qualitative_must_use_explicit_null(self):
        for value in (0,1,.2,False,True,"0","",[],{},-1,2):
            with self.subTest(value=value):
                self.rejects(dict(note(),event_probability=value))

    def test_nonfinite_and_duplicate_json_keys(self):
        for raw in ("NaN", "Infinity", "-Infinity", "1e999", 'null, "event_probability":null'):
            path = self.root/"bad.json"
            path.write_text(as_json(note()).replace('"event_probability": null','"event_probability": '+raw))
            with self.assertRaises(ValueError):
                self.freeze(path,self.root/"v1")
            self.assertFalse((self.root/"v1").exists())

    def test_invalid_numerical_probability_or_reference_fails_before_writing(self):
        for key in ("event_probability","reference_probability"):
            for value in (None,True,False,"0",-.01,1.01):
                with self.subTest(field=key,value=value):
                    self.rejects(dict(number(.25),**{key:value}))

    def test_mixed_forecast_and_backfilled_scores_rejected(self):
        for name in ("brier","outcome","scenarios","resolution","reference_probability","instruments",
                     "shock_probability","shock_given_event","event_probability_sensitivity","reference_brier"):
            with self.subTest(field=name):
                self.rejects(dict(note(),**{name:0}))
        f = note()
        f["paths"][0]["probability"] = .5
        self.rejects(f)

    def test_duplicates_and_broken_references(self):
        for ids in ([],["missing"],["A","A"]):
            f = note()
            f["rationale"][0]["sources"] = ids
            self.rejects(f)
        for field in ("paths","evidence"):
            f = note()
            f[field].append(copy.deepcopy(f[field][0]))
            self.rejects(f)

    def test_clock_dates_and_window_order(self):
        for value in (None,False,"","2025-01-01","2025-01-01T00:00:00","2025-02-30T00:00:00Z",
                      "2025-01-01T00:00:00+01:60","2025-01-01T00:00:00+24:00","2025-01-01T00:00:00.0000001Z"):
            with self.subTest(value=value):
                self.rejects(dict(note(),as_of=value))
        self.rejects(dict(note(),as_of=START))
        self.rejects(dict(note(),window_end_exclusive=START))
        self.rejects(dict(note(),window_start_inclusive="2024-12-31T23:59:59Z"))

    def test_information_cutoff_across_timezones(self):
        for change in (dict(retrieved_at="2025-01-01T08:00:00.000001+08:00"),
                       dict(available_at=START),dict(published_at=START),dict(published_at=""),
                       dict(retrieved_at="2024-12-31T23:59:59Z")):
            with self.subTest(change=change):
                f = note()
                f["evidence"][0].update(change)
                self.rejects(f)
        f = note()
        f["evidence"][0]["retrieved_at"] = "2025-01-01T08:00:00+08:00"
        self.assertEqual(self.register(f)["timing"],"before_window")

    def test_at_start_is_late_and_missing_receipt_is_not_proof(self):
        r = self.register(note(),stamp="2025-01-02T00:00:00+00:00")
        self.assertEqual(r["timing"],"late_registration")
        self.assertEqual(self.inventory()["cohort_by_event"]["v1"],"late_registration")
        del self.book["cases"][0]["receipt"]
        self.assertEqual(self.inventory()["cohort_by_event"]["v1"],"no_separate_receipt")

    def test_exclusive_freeze_does_not_replace_files(self):
        self.register(note())
        old = (self.root/"v1/forecast.json").read_bytes()
        with self.assertRaises(FileExistsError):
            self.register(dict(note(),question="Changed"))
        self.assertEqual(old,(self.root/"v1/forecast.json").read_bytes())

    def test_duplicate_event_id_and_canonical_alias(self):
        self.register(note())
        self.register(note("CASE-1"),"v2")
        with self.assertRaises(ValueError):
            self.inventory()
        self.book["cases"].pop()
        self.register(note("other"),"v3")
        self.book["cases"][-1]["canonical_id"]="V1"
        with self.assertRaises(ValueError):
            self.inventory()

    def test_altered_receipt_even_when_observations_are_separate(self):
        f = note()
        receipt = self.register(f)
        self.resolve(f,"no")
        for change in (dict(timing="late_registration"),dict(event_id="other"),dict(forecast_sha256="bad"),
                       dict(reviewed_at=CUT),dict(registered_locally_at=CUT,reviewed_at=CUT),
                       dict(resolution=dict(status="pending",reason="x",outcome=0)),dict(evidence=[{}])):
            with self.subTest(change=change):
                self.save("v1/pending.json",dict(receipt,**change))
                with self.assertRaises(ValueError):
                    self.inventory()

    def test_legacy_pending_receipt_is_readable(self):
        old = self.register(note())
        old.pop("receipt_sha256")
        old.pop("receipt_version")
        self.save("v1/pending.json",old)
        self.assertEqual(self.inventory()["cohort_by_event"]["v1"],"qualitative_before_window")

    def test_ledger_future_review_and_before_receipt(self):
        self.register(note())
        self.book["as_of"] = CUT
        with self.assertRaises(ValueError):
            self.inventory()
        self.book["as_of"] = CHECK
        self.resolve(note(),"pending")
        obs = dict(observation(note()),reviewed_at=CUT)
        self.save("v1/observations.json",obs)
        with self.assertRaises(ValueError):
            self.inventory()

    def test_tampered_qualitative_aggregate_cannot_enter_scores(self):
        from research_log import summarize
        f = note()
        result = run_review(f,observation(f))
        result["event"].update(probability=0, brier=0, outcome=0)
        with self.assertRaises(ValueError):
            summarize([("test","id",result)])

    def test_pinned_observations_and_legacy_receipt(self):
        f = note()
        receipt = self.register(f)
        del receipt["receipt_sha256"], receipt["receipt_version"]
        self.save("v1/pending.json",receipt)
        self.resolve(f,"no")
        row = self.book["cases"][0]
        for name in ("receipt","observations"):
            row[name+"_file_sha256"] = digest((self.root/row[name]).read_bytes())
        self.assertEqual(self.inventory()["groups"]["test"]["status_counts"],{"no":1})
        for name in ("receipt","observations"):
            path = self.root/row[name]
            original = path.read_bytes()
            path.write_bytes(original+b" ")
            with self.assertRaises(ValueError):
                self.inventory()
            path.write_bytes(original)

    def test_subnormal_probability_input_cannot_become_real_zero(self):
        path = self.root/"underflow.json"
        for endpoint,raw in ((0,"1e-999"), (1,"0.999999999999999999999")):
            path.write_text(as_json(number(endpoint)).replace(
                f'"event_probability": {endpoint},',f'"event_probability": {raw},'))
            with self.assertRaises(ValueError):
                self.freeze(path,self.root/"v1")
            self.assertFalse((self.root/"v1").exists())

    def test_missing_receipt_checksum(self):
        receipt = self.register(note())
        del receipt["receipt_sha256"]
        self.save("v1/pending.json",receipt)
        with self.assertRaises(ValueError):
            self.inventory()

    def test_cli_bad_input_and_exclusive_output(self):
        def invoke(tool, *args):
            return subprocess.run([sys.executable,"-B",ROOT/"scripts"/tool,*args],
                                  cwd=self.root,capture_output=True)
        bad = self.save("input.json",dict(note(),event_probability=0))
        out = invoke("freeze.py",bad,"v1")
        self.assertEqual(out.returncode,2)
        self.assertNotIn(b"Traceback",out.stderr)
        self.assertFalse((self.root/"v1").exists())
        good = self.save("input.json",note())
        self.assertEqual(invoke("freeze.py",good,"v1").returncode,0)
        args = ("event_review.py","v1/forecast.json","v1/pending.json","--save","out.json")
        self.assertEqual(invoke(*args).returncode,0)
        saved = (self.root/"out.json").read_bytes()
        self.assertIsNone(read(self.root/"out.json")["event"]["brier"])
        self.assertEqual(invoke(*args).returncode,2)
        self.assertEqual(saved,(self.root/"out.json").read_bytes())

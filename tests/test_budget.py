import copy
import json
import random
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from batchbudget import PlanError, evaluate, load_plan

ROOT = Path(__file__).resolve().parents[1]


def plan():
    return {
        "version": 1,
        "currency": "USD",
        "budget": "10",
        "reserve": "0.5",
        "jobs": [
            {
                "id": "text",
                "items": 100,
                "max_attempts": 2,
                "meters": [
                    {"id": "in", "quantity": 4000, "rate": "2", "rate_units": 1000000},
                    {"id": "out", "quantity": 1000, "rate": "8", "rate_units": 1000000},
                ],
            }
        ],
    }


class EvaluationTests(unittest.TestCase):
    def test_exact_multiple_meter_totals(self):
        result = evaluate(plan())
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["planned_total"], "2.1")
        self.assertEqual(result["max_estimate"], "3.7")
        self.assertEqual(result["headroom"], "6.3")
        self.assertEqual(result["jobs"][0]["per_attempt_per_item"], "0.016")

    def test_exact_budget_passes(self):
        p = plan()
        p["budget"] = "3.7"
        self.assertEqual(evaluate(p)["status"], "pass")

    def test_one_billionth_over_budget_fails(self):
        p = plan()
        p["budget"] = "3.699999999"
        result = evaluate(p)
        self.assertEqual(result["status"], "over_budget")
        self.assertEqual(result["headroom"], "-0.000000001")

    def test_examples(self):
        p = load_plan(ROOT / "examples" / "pass.json")
        result = evaluate(p)
        self.assertEqual(result["planned_total"], "3.3")
        self.assertEqual(result["max_estimate"], "6.1")
        self.assertEqual(result["status"], "pass")
        self.assertEqual(evaluate(load_plan(ROOT / "examples" / "over-budget.json"))["status"], "over_budget")

    def test_zero_rate_zero_budget(self):
        p = plan()
        p["budget"] = "0"
        p.pop("reserve")
        for meter in p["jobs"][0]["meters"]:
            meter["rate"] = "0"
        self.assertEqual(evaluate(p)["max_estimate"], "0")
        self.assertEqual(evaluate(p)["status"], "pass")

    def test_microunits_exact(self):
        p = plan()
        p["budget"] = "0"
        p["reserve"] = "0"
        p["jobs"][0].update(items=1, max_attempts=1, meters=[
            {"id": "tiny", "quantity": 1, "rate": "0.000000001", "rate_units": 1000000000}
        ])
        self.assertEqual(evaluate(p)["max_estimate"], "0.000000000000000001")
        self.assertEqual(evaluate(p)["status"], "over_budget")

    def test_large_valid_values(self):
        p = plan()
        p["jobs"][0].update(items=10**12, max_attempts=100, meters=[
            {"id": "big", "quantity": 10**12, "rate": "999999999999.999999999", "rate_units": 1}
        ])
        result = evaluate(p)
        self.assertEqual(result["max_estimate"], "99999999999999999999900000000000000000.5")
        self.assertEqual(result["status"], "over_budget")

    def test_many_jobs_reserve_counted_once(self):
        p = plan()
        extra = copy.deepcopy(p["jobs"][0])
        extra["id"] = "another"
        p["jobs"].append(extra)
        self.assertEqual(evaluate(p)["max_estimate"], "6.9")

    def test_retry_never_reduces_bound(self):
        rng = random.Random(47)
        for _ in range(200):
            p = plan()
            j = p["jobs"][0]
            j["items"] = rng.randint(1, 10000)
            j["max_attempts"] = rng.randint(1, 99)
            m = j["meters"][0]
            m["quantity"] = rng.randint(0, 100000)
            m["rate"] = str(Decimal(rng.randint(0, 100000)) / Decimal(1000))
            initial = Decimal(evaluate(p)["max_estimate"])
            j["max_attempts"] += 1
            self.assertGreaterEqual(Decimal(evaluate(p)["max_estimate"]), initial)

    def test_reject_top_level_unknown(self):
        p = plan()
        p["budegt"] = "100"
        with self.assertRaises(PlanError):
            evaluate(p)

    def test_reject_unsupported_version(self):
        for version in [False, True, 1.0, 2, "1"]:
            with self.subTest(version=version):
                p = plan()
                p["version"] = version
                with self.assertRaises(PlanError):
                    evaluate(p)

    def test_reject_money_formats(self):
        for invalid in [-1, 1.1, True, None, "-0", "1e3", "00", "NaN", "Infinity", "0.0000000001", "2\n", "1000000000000"]:
            with self.subTest(invalid=invalid):
                p = plan()
                p["budget"] = invalid
                with self.assertRaises(PlanError):
                    evaluate(p)

    def test_reject_bad_quantity_attempts_and_items(self):
        for key, bad in [("items", 0), ("items", True), ("max_attempts", 101), ("max_attempts", 0)]:
            with self.subTest(key=key, bad=bad):
                p = plan()
                p["jobs"][0][key] = bad
                with self.assertRaises(PlanError):
                    evaluate(p)
        for key, bad in [("rate_units", 3), ("rate_units", True), ("quantity", -1), ("quantity", 1.0)]:
            with self.subTest(key=key, bad=bad):
                p = plan()
                p["jobs"][0]["meters"][0][key] = bad
                with self.assertRaises(PlanError):
                    evaluate(p)

    def test_reject_duplicate_job_id(self):
        p = plan()
        p["jobs"].append(copy.deepcopy(p["jobs"][0]))
        with self.assertRaises(PlanError):
            evaluate(p)

    def test_reject_duplicate_meter_id(self):
        p = plan()
        p["jobs"][0]["meters"].append(copy.deepcopy(p["jobs"][0]["meters"][0]))
        with self.assertRaises(PlanError):
            evaluate(p)

    def test_reject_empty_lists(self):
        for change in ["jobs", "meters"]:
            p = plan()
            if change == "jobs":
                p["jobs"] = []
            else:
                p["jobs"][0]["meters"] = []
            with self.assertRaises(PlanError):
                evaluate(p)

    def test_manifest_not_mutated(self):
        p = plan()
        original = copy.deepcopy(p)
        evaluate(p)
        self.assertEqual(p, original)

    def test_reject_unknown_meter_field(self):
        p = plan()
        p["jobs"][0]["meters"][0]["typo"] = "10"
        with self.assertRaises(PlanError):
            evaluate(p)


class LoaderTests(unittest.TestCase):
    def test_invalid_json(self):
        for raw in [b'{"budget": "1", "budget": "2"}', b'{"x": NaN}', b'[]', b'\xff', b'{', b'{"x": {"x": 0, "x": 1}}']:
            with self.subTest(raw=raw), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "plan.json"
                path.write_bytes(raw)
                with self.assertRaises(PlanError):
                    load_plan(path)

    def test_oversized_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "plan.json"
            path.write_bytes(b" " * 1_048_577)
            with self.assertRaises(PlanError):
                load_plan(path)

    def test_cli_pass_with_json(self):
        completed = subprocess.run(
            [sys.executable, "-m", "batchbudget", "check", "examples/pass.json", "--json"],
            cwd=ROOT, capture_output=True, text=True, check=False
        )
        self.assertEqual(completed.returncode, 0)
        self.assertEqual(json.loads(completed.stdout)["status"], "pass")

    def test_cli_fail_and_invalid_codes(self):
        for filename, expected in [("examples/over-budget.json", 1), ("nonexistent", 2)]:
            completed = subprocess.run(
                [sys.executable, "-m", "batchbudget", "check", filename],
                cwd=ROOT, capture_output=True, text=True, check=False
            )
            self.assertEqual(completed.returncode, expected)

    def test_help(self):
        completed = subprocess.run([sys.executable, "-m", "batchbudget", "--help"], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(completed.returncode, 0)


if __name__ == "__main__":
    unittest.main()

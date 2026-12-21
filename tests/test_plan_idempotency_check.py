import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from plan_idempotency_check import check_plan, retry_horizon

ROOT = os.path.join(os.path.dirname(__file__), "..")


def codes(report):
    return {f["code"] for f in report["findings"]}


def step(**kw):
    base = {"id": "s1", "action": "x.y", "side_effect": "write",
            "retries": {"max_attempts": 1}}
    base.update(kw)
    return base


class TestIdempotencyCheck(unittest.TestCase):
    def test_safe_example(self):
        with open(os.path.join(ROOT, "examples/safe-plan.json")) as fh:
            report = check_plan(json.load(fh))
        self.assertEqual(report["verdict"], "SAFE")
        self.assertEqual(report["findings"], [])

    def test_unsafe_example(self):
        with open(os.path.join(ROOT, "examples/unsafe-plan.json")) as fh:
            report = check_plan(json.load(fh))
        self.assertEqual(report["verdict"], "UNSAFE")
        self.assertIn("retry-without-key", codes(report))
        self.assertIn("key-collision", codes(report))
        self.assertIn("dedupe-too-short", codes(report))

    def test_single_attempt_mutation_needs_no_key(self):
        report = check_plan({"plan_id": "p", "steps": [step()]})
        self.assertEqual(report["verdict"], "SAFE")

    def test_read_only_retries_need_no_key(self):
        s = step(side_effect="read", retries={"max_attempts": 4})
        self.assertEqual(check_plan({"steps": [s]})["verdict"], "SAFE")

    def test_retry_without_key_is_blocker(self):
        s = step(side_effect="pay", retries={"max_attempts": 2})
        report = check_plan({"steps": [s]})
        self.assertEqual(report["verdict"], "UNSAFE")
        self.assertIn("retry-without-key", codes(report))

    def test_static_key_warns(self):
        s = step(retries={"max_attempts": 2}, idempotency_key="fixed",
                 dedupe_window_seconds=9999)
        report = check_plan({"steps": [s]})
        self.assertEqual(report["verdict"], "RISKY")
        self.assertIn("static-key", codes(report))

    def test_run_scoped_key_ok(self):
        s = step(retries={"max_attempts": 2, "backoff_seconds": 1},
                 idempotency_key="{run_id}:{step_id}",
                 dedupe_window_seconds=9999)
        self.assertEqual(check_plan({"steps": [s]})["verdict"], "SAFE")

    def test_key_collision_across_steps(self):
        a = step(id="a", idempotency_key="{run_id}:same")
        b = step(id="b", idempotency_key="{run_id}:same")
        report = check_plan({"steps": [a, b]})
        self.assertIn("key-collision", codes(report))

    def test_step_id_template_avoids_collision(self):
        a = step(id="a", idempotency_key="{run_id}:{step_id}")
        b = step(id="b", idempotency_key="{run_id}:{step_id}")
        self.assertNotIn("key-collision",
                         codes(check_plan({"steps": [a, b]})))

    def test_dedupe_shorter_than_horizon_blocks(self):
        s = step(retries={"max_attempts": 3, "backoff_seconds": 100},
                 idempotency_key="{run_id}:{step_id}",
                 dedupe_window_seconds=150)
        self.assertIn("dedupe-too-short", codes(check_plan({"steps": [s]})))

    def test_retry_horizon_doubles_backoff(self):
        self.assertEqual(
            retry_horizon({"max_attempts": 4, "backoff_seconds": 10}), 70)
        self.assertEqual(retry_horizon({"max_attempts": 1}), 0)

    def test_retry_on_client_error_warns(self):
        s = step(side_effect="read",
                 retries={"max_attempts": 2, "retry_on": [404, 503]})
        self.assertIn("retry-on-client-error",
                      codes(check_plan({"steps": [s]})))

    def test_unbounded_retries_block(self):
        s = step(retries={"max_attempts": None})
        report = check_plan({"steps": [s]})
        self.assertEqual(report["verdict"], "UNSAFE")
        self.assertIn("unbounded-retries", codes(report))

    def test_missing_dedupe_window_warns(self):
        s = step(retries={"max_attempts": 2},
                 idempotency_key="{run_id}:{step_id}")
        self.assertIn("no-dedupe-window", codes(check_plan({"steps": [s]})))

    def test_many_attempts_warns(self):
        s = step(side_effect="read", retries={"max_attempts": 9})
        self.assertIn("many-attempts", codes(check_plan({"steps": [s]})))

    def test_empty_plan_is_safe(self):
        self.assertEqual(check_plan({"steps": []})["verdict"], "SAFE")


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Check an inspectable plan can be retried without double-executing effects.

Retries are where agents quietly do damage twice: a payment sent again, an
email duplicated, a record created a second time. Before a human approves a
plan, this checks every step's retry story:

- a mutating step that may run more than once must carry an idempotency key
- keys must be unique per step and scoped to the run (a static key collides
  with yesterday's run and silently suppresses a real action)
- the server-side dedupe window must outlast the whole retry horizon
- retrying on 4xx client errors is pointless and flagged
- unbounded retries are never acceptable on a side-effecting step

Plan format (JSON):
{
  "plan_id": "refund-flow",
  "steps": [
    {"id": "charge", "action": "payments.charge", "side_effect": "pay",
     "retries": {"max_attempts": 3, "backoff_seconds": 10,
                 "retry_on": [429, 500, 503]},
     "idempotency_key": "{run_id}:{step_id}",
     "dedupe_window_seconds": 86400}
  ]
}

Verdict: SAFE (exit 0), RISKY - warnings only (exit 1),
UNSAFE - at least one blocker (exit 2).
"""
import argparse
import json
import sys

MUTATING = {"write", "delete", "send", "pay", "execute", "admin"}
NON_RETRYABLE = {400, 401, 403, 404, 409, 422}
MAX_SANE_ATTEMPTS = 5


def retry_horizon(retries):
    """Worst-case seconds from first attempt to last, with doubling backoff."""
    attempts = retries.get("max_attempts") or 1
    backoff = retries.get("backoff_seconds") or 0
    return sum(backoff * (2 ** i) for i in range(max(attempts - 1, 0)))


def check_step(step):
    findings = []  # (severity, code, message)
    sid = step.get("id", "<unnamed>")
    effect = str(step.get("side_effect", "none")).lower()
    mutating = effect in MUTATING
    retries = step.get("retries") or {}
    attempts = retries.get("max_attempts", 1)
    key = step.get("idempotency_key")
    dedupe = step.get("dedupe_window_seconds")

    if attempts is None or (isinstance(attempts, (int, float)) and attempts < 0):
        findings.append(("blocker", "unbounded-retries",
                         f"{sid}: retries are unbounded on a '{effect}' step"))
        attempts = 1
    if isinstance(attempts, (int, float)) and attempts > MAX_SANE_ATTEMPTS:
        findings.append(("warning", "many-attempts",
                         f"{sid}: {attempts} attempts is a lot; "
                         "long retry chains hide real failures"))

    if mutating and attempts and attempts > 1 and not key:
        findings.append(("blocker", "retry-without-key",
                         f"{sid}: '{effect}' step may run {attempts}x with no "
                         "idempotency key - a retry can double-execute it"))
    if mutating and key and "{run_id}" not in key and "{step_id}" not in key:
        findings.append(("warning", "static-key",
                         f"{sid}: idempotency key '{key}' is static - it will "
                         "collide with other runs and suppress real actions"))
    if not mutating and key:
        findings.append(("warning", "needless-key",
                         f"{sid}: read-only step carries an idempotency key; "
                         "harmless, but it suggests a mislabelled side effect"))
    if mutating and attempts and attempts > 1 and key and dedupe is None:
        findings.append(("warning", "no-dedupe-window",
                         f"{sid}: key present but no dedupe_window_seconds - "
                         "cannot verify the server remembers it long enough"))
    if dedupe is not None and attempts and attempts > 1:
        horizon = retry_horizon(retries)
        if dedupe < horizon:
            findings.append(("blocker", "dedupe-too-short",
                             f"{sid}: dedupe window {dedupe}s expires before "
                             f"the {horizon}s retry horizon ends"))

    bad = sorted(set(retries.get("retry_on") or []) & NON_RETRYABLE)
    if bad:
        findings.append(("warning", "retry-on-client-error",
                         f"{sid}: retry_on includes {bad} - client errors "
                         "do not fix themselves on retry"))
    return findings


def check_plan(plan):
    steps = plan.get("steps") or []
    findings = []
    for step in steps:
        findings.extend(check_step(step))

    seen = {}
    for step in steps:
        key = step.get("idempotency_key")
        if not key:
            continue
        rendered = key.replace("{step_id}", step.get("id", ""))
        if rendered in seen:
            findings.append(("blocker", "key-collision",
                             f"{step.get('id')}: idempotency key collides "
                             f"with step '{seen[rendered]}' - one of them "
                             "would be silently skipped"))
        else:
            seen[rendered] = step.get("id")

    blockers = [f for f in findings if f[0] == "blocker"]
    warnings = [f for f in findings if f[0] == "warning"]
    verdict = "UNSAFE" if blockers else ("RISKY" if warnings else "SAFE")
    return {"plan_id": plan.get("plan_id"), "steps": len(steps),
            "verdict": verdict, "blockers": len(blockers),
            "warnings": len(warnings),
            "findings": [{"severity": s, "code": c, "message": m}
                         for s, c, m in findings]}


def render(report):
    lines = [f"Plan {report['plan_id']}: {report['verdict']} "
             f"({report['blockers']} blockers, {report['warnings']} warnings, "
             f"{report['steps']} steps)"]
    for f in report["findings"]:
        mark = "✗" if f["severity"] == "blocker" else "!"
        lines.append(f"  {mark} [{f['code']}] {f['message']}")
    if not report["findings"]:
        lines.append("  ✓ every retry is safe to repeat")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("plan", help="path to plan JSON")
    parser.add_argument("--json", action="store_true", help="emit JSON")
    args = parser.parse_args(argv)
    with open(args.plan, encoding="utf-8") as fh:
        report = check_plan(json.load(fh))
    print(json.dumps(report, indent=2) if args.json else render(report))
    return {"SAFE": 0, "RISKY": 1, "UNSAFE": 2}[report["verdict"]]


if __name__ == "__main__":
    sys.exit(main())

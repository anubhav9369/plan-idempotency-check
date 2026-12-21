# plan-idempotency-check

Check an inspectable plan can be retried without double-executing its effects.

Retries are where agents quietly do damage twice — a payment sent again, an
email duplicated, a record created a second time. Before a human approves a
plan, this verifies every step's retry story:

- a mutating step (`write`/`delete`/`send`/`pay`/`execute`/`admin`) that may
  run more than once must carry an idempotency key
- keys must be unique per step and scoped with `{run_id}`/`{step_id}` — a
  static key collides with other runs and silently suppresses real actions
- the server-side dedupe window must outlast the whole retry horizon
  (doubling backoff included)
- retrying on 4xx client errors (400/401/403/404/409/422) is flagged
- unbounded retries on a side-effecting step are a blocker

## Usage

```bash
python3 plan_idempotency_check.py examples/safe-plan.json     # SAFE, exit 0
python3 plan_idempotency_check.py examples/unsafe-plan.json   # UNSAFE, exit 2
python3 plan_idempotency_check.py examples/safe-plan.json --json
```

Verdicts: `SAFE` (0), `RISKY` — warnings only (1), `UNSAFE` — blockers (2),
so it can gate an approval step in CI or in an agent runtime.

## Plan format

```json
{
  "plan_id": "refund-flow",
  "steps": [
    {"id": "refund", "action": "payments.refund", "side_effect": "pay",
     "retries": {"max_attempts": 3, "backoff_seconds": 10,
                 "retry_on": [429, 500, 503]},
     "idempotency_key": "{run_id}:{step_id}",
     "dedupe_window_seconds": 86400}
  ]
}
```

Part of a series of small checks for trustworthy, human-approved agent plans:
inspectable steps, explicit side effects, and a human gate before anything
irreversible runs.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

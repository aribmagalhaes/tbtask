# Coder-safe Insights — offer-planner-repair

Run: 2026-12-02T09:48:06Z | Source: /run-coder-insights | Task: tasks/offer-planner-repair
Checks run (only these four — no trials, no full Insights, no dynamic calibration, no step diagnostic):
`housekeeping`, `env_hygiene`, `doc_drift`, `metadata_accuracy`

## Results

| Check | Result | Finding |
|---|---|---|
| `housekeeping` | PASS | No scaffold artifacts, hardcoded host paths, math-spacing, or clutter issues. |
| `env_hygiene` | PASS | No Dockerfile/`test.sh` hygiene patterns flagged. |
| `doc_drift` | PASS | `task.toml` carries none of the audited prose fields (`difficulty_explanation`, `solution_explanation`, `verification_explanation`), so there is no prose to contradict `instruction.md`. |
| `metadata_accuracy` | **FAIL** | `task.toml` has none of the four audited prose fields and no `expert_time_estimate_hours` at all — the check's own playbook treats a missing/empty difficulty or expert-time field as a fail, independent of whether any existing prose is wrong. |

## Fixes applied

None. `housekeeping`, `env_hygiene`, and `doc_drift` were already clean — nothing to fix. The `metadata_accuracy` finding has no safe mechanical fix (see below).

## Still open / expert flags

- **`metadata_accuracy` (expert flag, not safe to auto-fix):** `task.toml` is missing `difficulty_explanation`, `solution_explanation`, `verification_explanation`, and `expert_time_estimate_hours`. The grader verified the three recent code fixes are real and correctly reflected in `solution/ofpr_reference/native.py:105` (28-day-bounded prior-contact lookback), `native.py`/`estimation.py`'s exact-vs-sampled Shapley attribution split, and `tests/private/verifier/grade.py`'s new determinism re-check — so this is a *missing-prose* gap, not a *code-wrong* one. Writing accurate difficulty/solution/verification prose requires human judgment (effort estimate, difficulty rationale), so this was not auto-filled.
  - Note for the expert: the original task ingest (`/home/sandbox/INGEST.md`) contains drafted text for all four fields (including `expert_time_estimate_hours = 20`), which never made it into the delivered `task.toml`. That draft predates this session's three code fixes (the 28-day window bug, the exponential-attribution fix, and the determinism re-check), so it would need review/updating before being copied in, not a straight copy-paste.

## Overall gate: **NEEDS EXPERT**

(`metadata_accuracy` failing on a missing field is not a blocker to the task's functional correctness, but it is a real gap in the delivered metadata that needs an expert decision, not a mechanical fix.)

## Task fingerprint

```
TASK_FINGERPRINT=e0c9460dfce16fa2a5de63df78489de375f6ec1c4a78a3a36d2ac6c5bc1d157c
```

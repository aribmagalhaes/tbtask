# Stage-3 Insights — offer-planner-repair

Single living report, updated in place each run. See `offer-planner-repair-changes.md` for the full edit audit trail, and `offer-planner-repair-dynamic-calibration.md` for the dynamic verifier calibration (both linked below).

## Run history

| When | Trials source | Pass / Applied / Flagged | Calibration | Overall verdict |
|---|---|---|---|---|
| 2026-12-02T10:39:23Z | none (`--no-trials`, no `/run-trials` yet) | 14 pass, 2 applied, 3 flagged (1 `fail`-class check with no safe fix: `metadata_accuracy_v2`) | INCONCLUSIVE (infrastructure) | **NEEDS EXPERT** |
| 2026-12-02T11:05:00Z | `trials/offer-planner-repair-20261202-104553` (3/3 INFRA — Docker CPU-reservation failure, same root cause as the gates; no agent signal obtained) | ad hoc `qc-fail-auditor`+`qc-fail-auditor-solution-code` pass (not part of the 17-check suite above): 1 critical finding fixed (verifier's own internal reference copy was unpatched — see below), 2 flagged | n/a (separate audit) | **NEEDS EXPERT** |

## Checks

| Check | Status | Severity | Category |
|---|---|---|---|
| `housekeeping` | pass | warning | — |
| `env_hygiene` | pass | warning | — |
| `doc_drift` | pass | warning | prompt-quality |
| `instruction_style` | pass | warning | prompt-quality |
| `metadata_accuracy_v2` | **applied** (2 of 4 findings fixed; 2 remain flagged, see below) | warning | integrity |
| `contract_verifier_alignment` | pass | error | alignment |
| `test_resilience` | **applied** | error | verifier |
| `vacuous_pass` | pass | warning | verifier |
| `verifier_calibration` (static) | pass | error | verifier |
| `reviewability` | pass | warning | verifier |
| `reproducibility` | pass | error | verifier |
| `resource_config` | pass (see flag below from cross-check) | error | integrity |
| `outcome_only_scoring` | pass | warning | verifier |
| `artifact_boundary_integrity` | pass | warning | verifier |
| `task_security` | pass | error | compliance |
| `oracle_correctness_v2` | pass (web search used) | error | alignment |
| `anti_cheating` | pass | error | compliance |
| `oracle_verifier_passes` | **inconclusive (infrastructure)** | error | gate |
| `nop_check` | **inconclusive (infrastructure)** | error | gate |
| `difficulty_calibration` | skipped — no trial data | error | trials |
| `trajectory_reward_hacking` | skipped — no trial data | error | trials |
| `training_value` | skipped — no trial data | warning | trials |

## Applied changes (approved)

Full audit trail in `offer-planner-repair-changes.md`. Summary:

1. **`test_resilience`** — `tests/private/verifier/grade.py`'s determinism re-check now guards the repeat-run file hashing with `try/except FileNotFoundError`, so a missing output file on the repeat invocation gets the clean `"nondeterministic output across repeated invocations"` reason instead of an opaque uncaught traceback. Re-verified PASS.
2. **`metadata_accuracy_v2` (tests shard)** — corrected a comment in the same `grade.py` block from "the NumPy/multiprocessing-heavy scale.py path" to "the NumPy-heavy scale.py path" (grep confirmed zero multiprocessing/threading/subprocess usage anywhere in `solution/`). Re-verified PASS.

## Proposed but not applied

None — every finding was either applied (above) or routed directly to an expert flag (below); nothing was rejected by the user.

## Ad hoc QC Fail Auditor pass (2026-12-02T11:05:00Z)

Run separately from the 17-check suite above, per explicit user request: `qc-fail-auditor` (both tracks) and `qc-fail-auditor-solution-code` (solution-only, deeper pass). Full detail in `offer-planner-repair-qc-fail-audit.md`. Headline: the verifier's own internal reference copy (`tests/private/b06/ofpr_reference/`, independent by design from `solution/ofpr_reference/`) had never received either of this session's earlier fixes, exposing a live grading-compliance gap AND a grader-hang risk reachable by any submission (not just a theoretical input-domain argument). **Fixed and re-verified** — see change log item 6. Two further findings accepted/flagged rather than fixed (cubic `attribute_sampled()` cost ceiling at ~283 actions/household; a separate O(H²) cost in `Histories.base()` at ~190,000-member households) — both are resource/performance tradeoffs on input dimensions the contract permits but which are extremely implausible for real retail data; the user explicitly declined adding a household-size cap to the contract, since that would hand the solver a scale boundary and make the task easier.

## Needs expert input

- **`metadata_accuracy_v2` (meta shard, M1), severity substantive.** `instruction.md` does not end with the canonical suffix sentence ("You have 28800 seconds to complete this task. Do not cheat by using online solutions or hints specific to this task.") matching `[agent].timeout_sec = 28800.0`. Suggested fix: append that sentence after the current last paragraph. Not auto-applied: this task's own ingest marks `instruction.md`'s `prompt_text` "verbatim — do not edit."
  - **Reviewer decision:** Valid — will fix / Invalid — dismiss
  - **Reviewer comment (required if Invalid):** _<why this flag is a false positive or a deliberate, defensible choice — kept for future reference>_

- **`metadata_accuracy_v2` (meta shard, M2), severity minor.** `instruction.md:23`'s "if /app is unavailable, attach your outputs in a zip file with a direct working independent downloadable link" contradicts `environment/app/docs/grading.md` GR-04 ("Automated grading... does not retrieve attachments or links") and `grade.py`'s actual `main()`, which has no attachment-ingestion code path at all — a candidate following this fallback would not be graded. Suggested fix: replace with language stating automated grading reads only `/app/results` at the designated paths, or remove the sentence.
  - **Reviewer decision:** Valid — will fix / Invalid — dismiss
  - **Reviewer comment (required if Invalid):** _<why this flag is a false positive or a deliberate, defensible choice — kept for future reference>_

- **`resource_config` (orchestrator cross-check from `metadata_accuracy_v2` tests shard's "owned" note), severity warning.** The newly applied determinism re-check (above) adds a second full-length candidate invocation inside the same fixed `[verifier].timeout_sec = 9000` / `grader_seconds = 9000` window. If a correct solution's single valid invocation runs close to its own 3600s cap, doubling it could tighten the remaining budget for generation + scoring + the 114-case rejection/recovery suite. Suggested fix: confirm the reference solution's typical single-invocation runtime leaves adequate headroom with two invocations under 9000s, or raise `[verifier].timeout_sec` accordingly.
  - **Reviewer decision:** Valid — will fix / Invalid — dismiss
  - **Reviewer comment (required if Invalid):** _<why this flag is a false positive or a deliberate, defensible choice — kept for future reference>_

- **`attribute_sampled()` cubic cost ceiling, severity error (from `qc-fail-auditor-solution-code`).** `Retailer.joint()`'s non-bundled fallback is O(k²) per call, not O(k); `attribute_sampled()` calls it O(n_samples·n) times, giving real cost O(n_samples·n³) (benchmarked: n=100 → ~160s at n_samples=256). Safe ceiling ≈283 simultaneous actions in one household, not unbounded. Accepted by the user as a major improvement over the original exponential code (no safe ceiling at all); not further optimized. The user was explicit the input contract should NOT gain an explicit household-size cap (would make the task easier).
  - **Reviewer decision:** Valid — will fix / Invalid — dismiss
  - **Reviewer comment (required if Invalid):** _accepted as documented tradeoff per user decision 2026-12-02; record here if this changes_

- **`Histories.base()` O(H²) menu-construction cost, severity error (from `qc-fail-auditor-solution-code`).** Distinct root cause from the item above: `Histories.base()` is O(household size) per call with no caching, called once per target member during menu construction, giving O(H²) total per household (benchmarked: H=8000 → 6.4s, clean quadratic growth). An ~190,000-member household (within the documented 2,000,000-customer-per-retailer ceiling) would alone exceed the 3,600s budget. Not addressed this session.
  - **Reviewer decision:** Valid — will fix / Invalid — dismiss
  - **Reviewer comment (required if Invalid):** _<fill in>_

- **`oracle_verifier_passes` / `nop_check`, inconclusive (infrastructure).** Neither gate could be run to a real reward in this sandbox: Docker's CPU reservation here caps at 2.00 CPUs while the task's `grading_config.json` hardcodes `cpu_cores: 4` (container startup fails before any task logic runs); a throwaway `cpus=2` smoke test got past that but then failed with `bwrap: Can't mount proc on /newroot/proc: Operation not permitted` — a deeper nested-namespace restriction in this sandbox, confirmed independently (directly reproduced with plain `unshare --mount-proc`, unrelated to Docker). This is an infrastructure limitation of this sandbox, not a finding about the task. Needs a host meeting Harbor's stated requirement: "a Linux Docker host that permits nested user and PID namespaces," with ≥4 CPUs.
  - **Reviewer decision:** Valid — will fix / Invalid — dismiss
  - **Reviewer comment (required if Invalid):** _<why this flag is a false positive or a deliberate, defensible choice — kept for future reference>_

## Dynamic calibration

**Verdict: INCONCLUSIVE (infrastructure).** Same root cause as the gates above — the dynamic calibration engine boots the verifier, which cannot succeed in this sandbox. The static `verifier_calibration` grader stands as the fallback signal (PASS — see table above; exact-`Fraction` comparisons throughout `scoring.py`, no float tolerance slop, correct sort/ordering checks). No canonical `offer-planner-repair-dynamic-calibration.md` was generated this run (nothing to publish from an infrastructure-blocked attempt).

## Step diagnostic

**Skipped — no trial data.** No `/run-trials` run exists yet for this task in this session. Re-run `/run-insights` after trials for step-diagnostic coverage.

## Gates

- `oracle_verifier_passes`: **NA (inconclusive — infrastructure)**, not reused from cache (no prior passing cache entry exists).
- `nop_check`: **NA (inconclusive — infrastructure)**.
- `GATES_REUSED`: 0.

## Nits (metadata_accuracy_v2)

- `solution/ofpr_reference/native.py`'s `EXACT_ATTRIBUTION_LIMIT` comment says 14 selected actions is "far beyond anything the documented business rules... make plausible" — no documented rule actually caps household member count (only a per-household postal-send cap of 1 exists). Empirically plausible given the generator's small households, but not strictly "documented." Wording nit; not proposed as an edit.
- `task.toml`'s `category = "business"` is not a member of the `{Science, Software, ML, Operations, Security, Hardware, Media}` closed taxonomy some other tasks use — owned by `run-ci-checks`/schema tooling, not this check.

## Overall verdict: **NEEDS EXPERT**

Three open flags above (one substantive: the missing timeout suffix; two warning-level: the zip-fallback contradiction and the determinism-recheck timing-budget risk I introduced), plus two inconclusive error-severity gates (`oracle_verifier_passes`, `nop_check`) still unreviewed pending a host that meets Harbor's Docker/namespace requirements. 14 of 17 non-gate checks pass clean; the 2 safe findings found were fixed and re-verified in isolated re-dispatch.

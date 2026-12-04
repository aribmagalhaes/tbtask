# QC Fail Auditor — offer-planner-repair

Run: 2026-12-02T11:05:00Z | Skills: `qc-fail-auditor` v1.6.0 (both tracks) + `qc-fail-auditor-solution-code` v1.6.0 (solution-only, deeper S.1-S.12 pass), run ad hoc per user request after the build/insights/trials cycle.

Both skills were run by reading their `SKILL.md` directly (they set `disable-model-invocation`). Full strict-JSON verdicts are preserved in this session's transcript; this report summarizes the findings, the fix applied, and what remains open.

## Finding 1 — verifier scores every submission against an unpatched reference (FIXED)

**Auditor:** `qc-fail-auditor` | **Category:** `overconstrained_unit_test` (effectively a correctness defect in the verifier's own grading-truth computation) | **Severity:** error | **Evidence:** executed

`tests/private/run_verifier.sh` sets `PYTHONPATH` so `tests/private/verifier/scoring.py` imports `ofpr_reference` from `tests/private/b06/ofpr_reference/` — an independent, sealed copy of the reference implementation, kept separate from `solution/ofpr_reference/` by design (so the verifier's internal "truth" computation isn't literally the audited deliverable). Earlier in this session, two fixes were applied to `solution/ofpr_reference/` only:
1. `Histories.base()`'s prior-contact lookback bounded to the documented 28 days (TM-04).
2. `predict()`/`attribute()` split into an exact path (≤14 selected actions per household) and a new permutation-sampled `attribute_sampled()` (>14), replacing an unbounded exponential Shapley enumeration.

Neither fix had been ported to the b06 copy. Proven with an executed differential test on a real sample retailer: an identical 42-action plan, scored once by the patched model and once by the unpatched b06 model, diverged ~5% on point estimate and ~16% on width (the GR-03 width-gate comparator). GR-02's profit floor and GR-03's coverage-hit truth were confirmed independent of this bug (computed via a separate DGP-exact certifier in `tests/private/b06/review/qualify_native.py`), so only the width gate was exposed by the TM-04 part.

**More severe implication:** `scoring.py`'s `chosen` list — fed directly into `self.model.predict(chosen)` — is built from the **submitted `plan.csv`**, grouped by household, with no household-size cap on this (non-scale) code path. That means the verifier's own scoring step, for *any* submission during real grading, was still running the original exponential-blowup Shapley code. This was a grader-hang/resource-exhaustion risk during actual grading, not just a theoretical input-domain argument.

**Fix applied (user-approved):** ported the identical edits already approved for `solution/ofpr_reference/{native,estimation}.py` to the b06 copies. Both files were byte-identical to the pre-fix originals before this edit, so it was a direct, mechanical port of an already-reviewed change — not a reimplementation. Re-verified:
- TM-04 boundary witness (10/28/29/40-day contact ages) behaves identically in the patched b06 copy.
- `EXACT_ATTRIBUTION_LIMIT=14` and `attribute_sampled()` confirmed present and wired via source inspection.
- `solution/ofpr_reference/{native,estimation}.py` and the b06 copies are now byte-identical.
- `scale.py` (already identical between the two copies) confirmed unaffected — its `Counted`/`read_cohorts` path caps households at ≤3 members, well under the 14-action threshold, so it never needed this fix.
- `tests/private/reference_patch/` (a separate manual reviewer-reproduction utility, confirmed **not** part of the live `run_verifier.sh` grading path) automatically benefits from this fix too, since its `install.sh` copies directly from the now-patched `tests/private/b06/ofpr_reference/*.py`.
- Static gates (compile check, `check_pipeline_leak.py`, `check_consistency.py`) re-run clean, no new regressions.

Full audit trail in `offer-planner-repair-changes.md`, item 6.

## Finding 2 — `attribute_sampled()` is cubic, not linear, in real cost (accepted residual risk)

**Auditor:** `qc-fail-auditor-solution-code` | **Category:** `solution_universal_requirement_gap` (S.12 budget) | **Severity:** error | **Evidence:** executed

`Retailer.joint()`'s non-bundled fallback is O(k²) per call (not O(k) as the fix's own docstring assumed), and `attribute_sampled()` calls it O(n_samples·n) times, making the real cost O(n_samples·n³). Benchmarked directly on the shipped function: n=100 at the real n_samples=256 → ~160s, fitting the cubic model almost exactly. Extrapolated safe ceiling: ≈283 simultaneous actions in one household before exceeding the 3,600s combined budget alone. No documented cap on household size or per-household action count exists in `plan_rules.md`/`file_format.md`.

**Disposition (user decision):** accepted as a major improvement over the status quo ante — the original exponential code had no safe ceiling at all (broke down around n≈20-30); this raises it to ≈283, an input scale implausible for real retail household data. Not further optimized. The user was explicit that the task's input contract should **not** gain an explicit household-size cap, since that would make the task easier by handing the solver a scale boundary to rely on.

- **Reviewer decision:** Valid — will fix / Invalid — dismiss
- **Reviewer comment (required if Invalid):** _<accepted as documented tradeoff; record if this changes>_

## Finding 3 — `Histories.base()` is O(household size) per call, called once per target member → O(H²) per household (open flag)

**Auditor:** `qc-fail-auditor-solution-code` | **Category:** `solution_universal_requirement_gap` (S.12 budget) | **Severity:** error | **Evidence:** executed

Independent of findings 1/2 — this is `Histories.base()`'s own per-call cost (O(household size), no caching) times the number of times it's invoked during menu construction (once per target member of the household). Benchmarked on the real function: clean quadratic growth, H=8000 → 6.4s. An ~190,000-member household (within the documented 2,000,000-customer-per-retailer ceiling) would alone exceed the 3,600s budget. No household-size cap exists anywhere in the docs.

**Disposition:** not addressed this session. Flagged for expert review — same category of tradeoff as finding 2 (a resource/performance gap on an input dimension the contract technically permits but is extremely implausible for real retail data), but a distinct root cause (menu construction, not Shapley attribution) that a fix would need to address separately (e.g. per-member prior-contact counts computed by scanning only that member's own contact list, cached per household/instant/episode, instead of re-scanning the full cohort for every target).

- **Reviewer decision:** Valid — will fix / Invalid — dismiss
- **Reviewer comment (required if Invalid):** _<fill in>_

## Corroborated, not re-filed

Both audits independently re-derived the same conclusion as an earlier, less rigorous QC pass on `interval_multiplier=1.4852396297076327`: GR-03's width gate only requires the submission's coverage/width to satisfy gates relative to the private reference, never to reproduce the reference's own multiplier, so it is an allowed algorithm parameter, not a hardcoded required inference. Not filed by either audit.

## Overall

- **Finding 1: FIXED** and re-verified (the most severe item — closes both a grading-compliance gap and a live grader-hang risk).
- **Finding 2: accepted residual risk**, documented, no further action planned.
- **Finding 3: open flag** for expert/future work.

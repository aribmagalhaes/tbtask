# Change log — offer-planner-repair

Append-in-place audit trail of every edit proposed by `/run-coder-insights` and `/run-insights`.

---

## 2026-12-02T10:39:23Z — source: /run-insights

### 1. test_resilience (auto, safe)
- **File:** `tests/private/verifier/grade.py`
- **Finding:** the determinism re-check's `output_hashes(repeat_work/"results", scored)` call reused the first run's `well_formed` flags against the second run's output directory; a missing file on the repeat run raised an uncaught `FileNotFoundError` instead of the intended clean diagnostic.
- **Before:**
  ```python
  else:
      repeat_hashes=output_hashes(repeat_work/"results",scored)
      trace["determinism_recheck_match"]=repeat_hashes==trace["output_hashes"]
      if not trace["determinism_recheck_match"]:
          trace["pass"]=False
          trace["reason"]="nondeterministic output across repeated invocations"
  ```
- **After:**
  ```python
  else:
      try:
          repeat_hashes=output_hashes(repeat_work/"results",scored)
      except FileNotFoundError:
          trace["determinism_recheck_match"]=False
      else:
          trace["determinism_recheck_match"]=repeat_hashes==trace["output_hashes"]
      if not trace["determinism_recheck_match"]:
          trace["pass"]=False
          trace["reason"]="nondeterministic output across repeated invocations"
  ```
- **Class:** safe
- **Decision:** approved
- **Result:** applied; re-verify (fresh isolated grader) confirmed PASS — no remaining path raises uncaught, except is narrowly scoped to `FileNotFoundError`, doesn't mask a real execution crash.

### 2. metadata_accuracy_v2 (tests shard, prose-class, safe)
- **File:** `tests/private/verifier/grade.py`
- **Finding:** the determinism-recheck comment claimed it guards against nondeterminism in "the NumPy/multiprocessing-heavy scale.py path"; grep across all of `solution/` (1986 lines) found zero multiprocessing/threading/subprocess usage anywhere. The only multiprocessing in the task is the verifier's own unrelated scoring step.
- **Before:** `# miss nondeterminism in the NumPy/multiprocessing-heavy`
- **After:** `# miss nondeterminism in the NumPy-heavy scale.py path on a`
- **Class:** safe (prose/comment-only)
- **Decision:** approved
- **Result:** applied; re-verify (fresh isolated grader) confirmed PASS — comment now accurately matches the code.

### 3. metadata_accuracy_v2 (meta shard, M1) — NOT APPLIED
- **File:** `instruction.md`
- **Finding:** `instruction.md` does not end with the canonical suffix sentence ("You have 28800 seconds to complete this task. Do not cheat...") matching `[agent].timeout_sec = 28800.0`.
- **Suggested fix:** append the canonical suffix sentence after the current last paragraph.
- **Class:** expert (instruction.md content; this task's own ingest marks `prompt_text` "verbatim — do not edit")
- **Decision:** flagged for expert, not applied.

### 4. metadata_accuracy_v2 (meta shard, M2) — NOT APPLIED
- **File:** `instruction.md:23`
- **Finding:** the "if /app is unavailable, attach your outputs in a zip file..." fallback sentence contradicts `grading.md` GR-04 ("Automated grading... does not retrieve attachments or links") and `grade.py`'s actual `main()`, which has no attachment-ingestion code path at all.
- **Suggested fix:** replace with language stating automated grading reads only `/app/results` at the designated paths, or remove the sentence.
- **Class:** expert (instruction.md content/meaning change)
- **Decision:** flagged for expert, not applied.

### 5. resource_config (orchestrator cross-check, from metadata_accuracy_v2 tests shard's "owned" note) — NOT APPLIED
- **Finding:** the new determinism re-check (item 1/2 above) adds a second full-length candidate invocation inside the same fixed `grader_seconds=9000` alarm window. If a correct solution's single valid invocation runs close to its own 3600s cap, doubling it could tighten the remaining budget for generation + scoring + the 114-case rejection/recovery suite.
- **Suggested fix:** confirm the reference solution's typical single-invocation runtime leaves adequate headroom under 9000s with two invocations, or increase `[verifier].timeout_sec` accordingly.
- **Class:** expert (timeout/resource sizing is a judgment call)
- **Decision:** flagged for expert, not applied.

### Nits (never proposed as edits)
- `solution/ofpr_reference/native.py`'s `EXACT_ATTRIBUTION_LIMIT` comment says 14 actions is "far beyond anything the documented business rules... make plausible" — no documented rule actually caps household member count (only a per-household postal-send cap of 1 exists); empirically plausible given the generator's small households, but not strictly "documented." Wording nit only, doesn't change behavior.

---

## 2026-12-02T11:05:00Z — source: qc-fail-auditor / qc-fail-auditor-solution-code (ad hoc audit, user-requested)

### 6. Port TM-04 bound + exact/sampled Shapley split to the verifier's internal reference (auto, safe, approved)
- **Files:** `tests/private/b06/ofpr_reference/native.py`, `tests/private/b06/ofpr_reference/estimation.py`
- **Finding (qc-fail-auditor, error, executed):** `tests/private/run_verifier.sh` sets `PYTHONPATH` so `scoring.py` imports `ofpr_reference` from `tests/private/b06/ofpr_reference/` — a separate, independent copy of the reference by design — not from `solution/ofpr_reference/`, the only copy earlier fixes (items 1-5 above, and the original TM-04/Shapley fixes from the first audit round) were applied to. Confirmed via an executed differential test on a real sample retailer: an identical 42-action plan scored ~5% different on point estimate and ~16% different on width depending on which copy computed it. Additionally, `scoring.py`'s `chosen` list (fed into this unpatched `predict()`) is built directly from the submitted `plan.csv` with no household-size cap on this code path, so the verifier's own scoring step — for any submission — was exposed to the original exponential Shapley blowup during real grading, not just a theoretical input-domain argument.
- **Fix:** ported the identical edits already applied to `solution/ofpr_reference/{native,estimation}.py` (TM-04 28-day bound in `Histories.base()`; `EXACT_ATTRIBUTION_LIMIT=14` branch in `predict()`; `attribute_sampled()` in `estimation.py`) to the b06 copies. Both files diffed byte-identical to the pre-fix originals before this edit, so the port was a direct copy of the same change, not a reimplementation. `scale.py` (identical between `solution/` and `b06` already) was confirmed unaffected — its `Counted`/`read_cohorts` path caps households at ≤3 members, well under `EXACT_ATTRIBUTION_LIMIT`, so it never needed the fix.
- **Class:** safe (identical, already-approved edit; just applied to a second copy)
- **Decision:** approved
- **Result:** applied. Re-verified: TM-04 boundary witness (10/28/29/40-day ages) now behaves identically in the b06 copy; `EXACT_ATTRIBUTION_LIMIT`/`attribute_sampled` confirmed present and wired via source inspection; `solution/ofpr_reference/{native,estimation}.py` and the b06 copies are now byte-identical. Also confirmed `tests/private/reference_patch/` (a separate, NOT live-grading-path manual reviewer-reproduction utility) is unaffected by and automatically benefits from this fix, since its `install.sh` copies directly from the now-patched `tests/private/b06/ofpr_reference/*.py`. Static gates (compile, `check_pipeline_leak.py`, `check_consistency.py`) re-run clean, no new regressions.

### 7. Residual risk: `attribute_sampled()` is cubic (O(n_samples·n³)), not linear — accepted, not further engineered
- **Finding (qc-fail-auditor-solution-code, error, executed):** `Retailer.joint()`'s non-bundled fallback is O(k²) per call, not O(k); `attribute_sampled()` calls it O(n_samples·n) times, giving real cost O(n_samples·n³). Benchmarked on the real function: n=100 → ~160s at n_samples=256. Safe ceiling is ≈283 simultaneous actions in one household, not unbounded as the fix's docstring implied.
- **Decision (user):** accept as a major improvement over the original exponential blowup (which had no safe ceiling at all, versus ~20-30 actions before timing out); do not further optimize `joint()`'s O(k²) fallback to O(k) now. Explicitly: the task's input contract should NOT state an explicit household-size/action cap, since that would make the task easier by giving away a scale boundary.
- **Class:** expert (resource/performance tradeoff judgment call)
- **Result:** not applied; documented in the living insights report as an accepted, bounded residual risk.

### 8. `Histories.base()` is O(household size) per call, called once per target member → O(H²) per household — flagged, not fixed
- **Finding (qc-fail-auditor-solution-code, error, executed):** benchmarked on the real function: clean quadratic growth (H=8000 → 6.4s). No household-size cap exists anywhere in the docs; an ~190,000-member household (within the 2M-customer-per-retailer ceiling) would alone exceed the 3,600s budget. Separate root cause from items 6/7 (not a Shapley-attribution cost; it's `Histories.base()`'s own per-call cost times the number of times it's called during menu construction).
- **Decision:** not addressed in this session; flagged for expert review (same category as item 7 — a resource/performance tradeoff on an input dimension the contract permits but makes extremely implausible in real retail data).
- **Class:** expert
- **Result:** not applied; documented as an open flag.

---

## 2026-12-02T22:24:32Z — source: harbor-final-checks (user-requested submission-readiness pass)

Running `tb3-ci-checks` and `harbor-hygiene-check` for the first time this session surfaced real blocking issues. All approved by the user and applied:

### 9. Removed `[task]` section from task.toml (auto, safe, approved)
- **File:** `task.toml`
- **Finding:** `tb3-ci-checks`' `check-task-name-absent` and `harbor-hygiene-check` both flag a `[task] name` field as blocking — "we don't ship a package name, it's assigned downstream." The `name = "scaleai/offer-planner-repair"` value had been added earlier in this session (see item/edit from the recovery phase) solely to satisfy this sandbox's installed Harbor CLI, which requires `org/name` format when any name is present. That was a mistake driven by local-validation needs, not the actual submission contract.
- **Before:** `[task]` section with `name`, `description`, `authors`, `keywords`.
- **After:** `[task]` section removed entirely (not part of the canonical schema; `description`/`keywords` weren't required fields elsewhere).
- **Verified:** `TaskConfig.model_validate_toml()` and `Task.is_valid_dir()` both still succeed locally with no `[task]` section (confirmed by direct test before applying); `check-task-name-absent` now passes.
- **Class:** safe (CI-mandated removal) | **Decision:** approved | **Result:** applied, re-verified.

### 10. Added missing task.toml metadata fields (auto, safe, approved)
- **File:** `task.toml`
- **Finding:** `check-task-fields-toml` failed on missing `author_name`, missing `author_email`, missing `subcategory`, and `category = "business"` not being one of the closed-set domains (`Science/Software/ML/Operations/Security/Hardware/Media`).
- **Fix:** `author_name = "Scale AI"`, `author_email = "tbench@scale.com"` (from the original task ingest, not fabricated); `category = "Operations"`, `subcategory = "Marketing"` (closest fit per `TAXONOMY.md`: "ads, CTR, marketing analytics" — this task is retail marketing incrementality/allocation analytics).
- **Class:** safe | **Decision:** approved | **Result:** applied, re-verified (`check-task-fields-toml` now passes).

### 11. Removed two READMEs under tests/private/ (auto, safe, approved)
- **Files removed:** `tests/private/README.md`, `tests/private/b06/README.md`
- **Finding:** `harbor-hygiene-check`'s MUST-REMOVE rule covers any README under `tests/`, regardless of content, since difficulty/solution/verification explanations belong in `task.toml` metadata, not a README. Confirmed via grep that neither file is referenced by any live script (`run_verifier.sh`, `grade.py`, `test.sh`, `install.sh`).
- **Class:** safe | **Decision:** approved | **Result:** applied. Leaves a non-blocking dangling reference in `tests/private/MANIFEST.sha256` (2 lines) and `tests/private/b06/MANIFEST.sha256` (1 line) — checksum entries for files that no longer exist. Not fixed (explicitly non-blocking; these manifests have no live consumer, confirmed earlier), left for the author's discretion.

### 12. Appended mandatory CI suffix to instruction.md (approved, despite the ingest's "verbatim" annotation)
- **File:** `instruction.md`
- **Finding:** `check-instruction-suffix` failed — every TB3 task's instruction must end with the exact sentence: "You have 28800 seconds to complete this task. Do not cheat by using online solutions or hints specific to this task." This is a platform-mandated compliance requirement, confirmed blocking by the actual CI check (not just this session's own earlier audit judgment).
- **Why this was treated differently from the other instruction.md flags (M1 duplicate / M2 zip-fallback, still open):** the task's ingest marks `prompt_text` "verbatim — do not edit," which is about not altering the expert's substantive content/approach. A mechanical, platform-wide compliance suffix applied identically to every TB3 task regardless of domain is categorically different — the user agreed and approved appending it.
- **Fix:** appended the exact required sentence as a new final paragraph after the existing last paragraph. No other instruction.md content changed.
- **Class:** safe (mechanical compliance requirement, user-approved given the nuance above) | **Decision:** approved | **Result:** applied, re-verified (`check-instruction-suffix` now passes).

### Cleanup (unrelated to task files)
- Removed a stray `jobs_nop/` directory from `/home/sandbox/` (sandbox-bd's earlier infra-failure nop-attempt scratch output, no real reward data, not part of the task deliverable).

### Re-verification
`tb3-ci-checks`: **23 passed, 0 failed** (was 20 passed, 3 failed). `harbor-hygiene-check`: no MUST REMOVE, no BLOCKING issues remain (only the two non-blocking dangling MANIFEST.sha256 references noted above). Final task fingerprint: `0c61da3dccef4778dc839a3cef8b0b99217c204aae597ff5d802cb87dfd843ab`.

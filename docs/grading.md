# OFPR-1 Grading

## GR-01 Authority and execution

These seven documents and grading_config.json define the execution, inputs, outputs and scoring. The command, public limits and numeric acceptance constants in the configuration apply wherever referenced in the contract. The legacy code is non-authoritative. Grading runs the submitted command offline using Python with its standard library and NumPy. The agent session time and verifier time are separate from the single graded valid invocation time. The CPU limit caps concurrent execution capacity. The memory limit is in bytes and covers the candidate process tree. Input files are read-only. The same public contract applies to visible and unseen retailers.

For automated grading, `/app/offerplan` and `/app/offerplan/bin` must be real directories. The launcher at `/app/offerplan/bin/offerplan` must be a regular executable file. None of these three paths may be a symbolic link.

The full valid invocation receives all hidden retailers at once. The grader also checks rejection and recovery on short separate invocations with the same command and resource ceilings. Success requires every layout, feasibility, profit, interval, runtime and rejection gate specified here. Agent workspace Internet availability is distinct from offline grading.

## GR-02 Valid plans and the profit threshold

For each retailer check the published outputs against the input roster and plan rules before evaluating profit. Check planned cost, channel usage and share fractions against exact independent counts. The grader computes the true expected incremental home-currency value V under PR-03 for the submitted plan. For that retailer the benchmark L is the value of a certified feasible plan. A valid certificate has L > 0 and proves an upper bound U on the true optimum with (U - L) / L no greater than benchmark_gap_ceiling. Each submitted plan must satisfy V >= plan_floor times L. The comparison includes equality and uses unrounded values. A violation on any retailer fails the plan gate.

## GR-03 Forecast coverage and width

Take one total interval per hidden retailer, plus each cell interval corresponding to a used cell in the submitted plan. Include every such interval once with equal weight. There are no unused-cell observations. An all-none plan still contributes its total interval. Assess the exact expected value of the same total or cell under PR-03. A hit is a true value greater than or equal to the lower endpoint and less than or equal to the upper endpoint, using the reported endpoints without re-rounding truth. Divide the number of hits by the number of assessed intervals. Require the result to be at least coverage_floor and at most coverage_ceiling.

Width is upper minus lower in home cents. For each assessed interval the private reference forecast uses the same observed retailer, the same submitted plan, the same total or used cell, and the same endpoint precision. Compare the candidate and reference sums of widths over the identical interval set. Require the candidate sum to be no greater than width_multiplier_ceiling times the reference sum. This is equivalent to comparing mean widths. A zero reference sum permits only a zero candidate sum. Make both comparisons with exact cross-products. Forecast point estimates and interval endpoints must obey OU-03 as published. Coverage and width gates apply to the pooled set. Per-retailer hit and width values can be reported as diagnostics.

## GR-04 Required behavior and manual delivery

The graded files must be present at the designated paths within the graded run. Invalid invocations are judged by the specified status, diagnostic and reserved output behavior. Repeated identical valid invocations must produce identical output bytes. Manual delivery outside grading does not change these requirements. Automated grading uses the designated paths and does not retrieve attachments or links.

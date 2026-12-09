# FAST comparison and calibrated scoring implementation plan

> Execute inline with executing-plans and test-driven-development. User approved
> continuation on 2026-11-24; no additional command-by-command questions.

**Goal:** Complete the common-executor FAST comparison and one trace-calibrated
development trial, without changing the frozen algorithm, network, or manuscript.

**Architecture:** Reuse the audited FAST exporter, graph adapter and old plans.
Keep calibration in this revision directory and retain all old outputs.
**Tech stack:** Python, existing C++ prefix scorer, SimAI/ns-3.
**Spec:** User-approved configuration recorded in conversation and below.

## Global constraints

- FAST: tree, seeds 83/97/109/131/149, 128 GPU, 4 MiB/rank, Zipf 1.2;
  remote slots 1/4, local slots 2, split pools for all four methods:
  FAST, frozen Resource-Order, Spreadout and large-first. 40 runs.
- Calibration: original tree/83/C4 first-stage trace; original pooled executor.
  Separate measured credit, data and ACK durations; complete alternating-cycle
  neighborhood. One search and one validation replay, not an iterative oracle.
- Each planning phase <=1800 s; each ns-3 <=120 s. No retry or overwrite.
- Test first formal Spreadout/FAST pair before continuing the matrix.
- No paper edits, upload, network parameter changes or failed-run retries.

## Review focus

Existing directories must not be overwritten; different input bytes must fail;
failed cells must not become speedups; calibration must preserve unequal credit
and ACK times; trace fitting must not be mistaken for predictive validation.

## Task 1 — formal FAST runner

- [x] Test 40 unique cells, input comparison, fresh-output guard, and failure gate.
- [x] Implement `run_fast_comparison.py`, using existing export/graph/run functions.
- [x] Run tests and first condition; continue only after transport audit passes.
- [x] Attempt original 40 cells across the first and remaining-only batches:
  33 successful, 7 failed; original failures retained and not retried.
- [ ] Complete a valid five-input FAST comparison: isolated queue initialization
  fix built and loader verified; corrected-backend rerun awaits explicit consent.

## Task 2 — isolated calibrated scorer

- [x] Test separate credit/data/ACK costs and trace completeness checks.
- [x] Implement scorer and verify original trace reconstruction before optimization.
- [x] Run one bounded search from frozen phase one and one packet replay.
- [x] Record prediction versus replay, including regressions; do not adopt on fit alone.

## Execution ledger

- Initial: no experiment process running; old results preserved. This project is
  not a Git checkout, so new revision files/results provide isolation; no commits.
- Pre-flight: tasks share only frozen inputs, not executors (FAST split pools;
  calibration original pooled slots). Their performance numbers are not pooled.
- Task 1: four controller tests RED -> GREEN; full suite 238 passed before run.
  Spreadout success 3740606 ns; FAST timeout with only initial credits emitted.
- Task 2: timing tests RED -> GREEN; full suite 244 passed. Source trace maximum
  event reconstruction error 1.82e-12 us. 278 accepted updates, 169.27 s worker,
  peak RSS 100108 KiB, actual replay 3255464 ns, worse than source 3168924 ns.
- Ruling: extend only revision multi-slot library to ABI 2 (fourth ACK field),
  keeping three-field input behavior. Historical libraries are content-addressed
  and retained; frozen paper algorithm untouched. Compatibility tests pass.
- FAST diagnosis: future-flow registration repeatedly scanned 32,132 ready
  credits. A 24k-flow registration test timed out at 5 s before the enqueue guard,
  then all seven runtime tests passed in 2.70 s after it. Full 128-GPU abstract
  graph diagnostic still exceeded 30 s: this is not yet a complete scaling fix.
- Final review: fresh read-only reviewer `review_revision_trial` found three
  important failure-path issues. All reproduced RED then fixed GREEN:
  failed seed preparation is memoized (no retries), failed audit timings are
  separated into invalid_measurements, cancelled planner process groups are
  terminated and reaped. Full suite: 247 passed, 3 subtests passed, 14.30 s.
- Review scope ruling: full native FAST fidelity and historical data validity
  were not re-reviewed by this source-code reviewer; retain earlier audits and
  do not infer a new fidelity certificate. Guard performance is supported only
  by registration tests, not a successful 128-GPU packet run.
- Post-run controller hardening changed controller source hashes, not the
  completed experiment records or scorer inputs/results. Existing manifests
  retain their original launch fingerprints. No experiments rerun after review.
- Current: both launched controllers exited. No background experiment remains.
  Remaining FAST cells are unattempted, not failed performance measurements.

## Continuation: indexed event dispatch

- Previous goal turn classified as progress: one completed development trial,
  failed FAST acceptance isolated, tests and evidence changed the next action.
- Full 24k-flow callback test RED (5 s timeout), not merely registration.
- Implement per-slot-pool ready indexes, examine only the earliest available-slot
  count entries. Preserve pass snapshots with readiness epochs; synchronous
  wakeups rebuild only the unvisited suffix. No simulated timing change.
- Nine runtime tests GREEN, including 36 synchronous/asynchronous full trace
  comparisons to preserved original scan executor. Full 128GPU FAST graph
  abstract callback diagnostic now completes in 1.05 s (formerly >30 s).
- Full suite 249 passed before continuation runner edits; seven controller tests
  passed after explicit pending-cell selection was added. Backend rebuilt at
  `.tools/packet-dag-backend-43f12d29ef4dd010/`.
- Launched `run_fast_comparison.py --output results/revision-fast-remaining-20261124
  --remaining-from results/revision-fast-comparison-20261124/manifest.json`.
  It excludes BOTH previously attempted cells, gates on unattempted 83/C4
  Spreadout and FAST, then proceeds through remaining conditions. No retry or
  timeout extension. Old backend results stay individually identified.

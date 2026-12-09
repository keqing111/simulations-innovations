# Approved recovery of the interrupted frozen study

User confirmed recovery of the 102 unattempted conditions on 2026-11-23.
Keep all original results immutable, including two timeouts and one uncommitted
run. No algorithm, demand, route, concurrency or transport changes.

1. Test inventory exclusion of terminal rows and orphan run directories.
2. Add a separate recovery entry with a fresh output directory; reuse old plans,
   generate only previously unattempted Leaf–Spine planning, preserve phase limits.
3. Verify the 257 + 1 + 102 inventory, frozen sources/backend, then launch.

Planning timeout: 1800 s per phase. Packet replay timeout: 120 s. No retries.
New output: `results/revision-concurrency-recover-20261123`.
Execution: `python3 -u revision_20261123/resume_study.py`.

## Implementation ledger

- Scope: recovery orchestration only; no scientific change.
- Workspace: the live project is not a Git checkout. Isolate the new entry and
  output in this project; do not alter the separate FAST export checkout.
- Review focus: orphan runs must never be promoted or retried; historical failures
  must stay excluded; partial planning folders must not trigger implicit retries.
- RED → GREEN: 5 recovery tests and 2 interrupted-summary tests. Baseline suite
  215 passed; after changes `python3 -m pytest -q`: 222 passed, 3 subtests passed.
- Dry run: 255 successes, 2 failures, 1 uncommitted run preserved; 102 pending
  = Leaf–Spine/131:30 + tree/149:36 + Leaf–Spine/149:36.
- Frozen source hashes, backend binary and libraries verified. Original
  `run_study.py` and `replay.py` match the original campaign fingerprints.
- Independent review: `review_resume_102`. Two important failure-path findings
  fixed with RED → GREEN tests: failed post-audit metrics are retained only in raw
  diagnostics; GNU timeout independently enforces each planning deadline if the
  controller dies. Full final suite: 225 passed, 3 subtests passed (13.23 s).
- Minor inventory-drift finding fixed by pinning the approved historical summary
  SHA-256 and orphan identity, not just aggregate counts. No deferred findings.
- Review scope ruling: algorithm quality, transport fidelity and performance are
  unchanged and outside recovery-code review. Their existing limitations remain;
  successful recovery is not evidence of algorithm improvement.

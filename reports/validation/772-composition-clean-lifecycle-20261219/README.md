# #772 composition-equivalent and clean SQLite lifecycle qualification

**Disposition: supplemental local diagnostic evidence; not runtime/baseline acceptance.**
No runtime implementation or accepted benchmark evidence changed. This branch adds an executable
diagnostic, its raw output, and a deterministic same-scope public lifecycle consistency test.
Only ordinary synthetic observations and existing qualification APIs are used.

## Source and method

* Main: `02204983b9889bdecde46cd4aead370b2e0712b9`; integrated candidate:
  `a3906c270e517fb2e777efc04163c0821d323d6a`. Separate clean worktrees, read-only runtime
  checkouts until the diagnostics completed.
* Python 3.12.16 / SQLite 3.55.0, respective pinned reference dependencies (listed in raw
  log result objects). No paid inference, no hosted Actions; local runs overlap and the host
  was not exclusive. Times describe these runs, not controlled throughput or an isolated
  measure of the journal code change.
* Full JSON composition calls `ConfiguredCompositionRuntime.retain` with the repository's
  validated reference composed runtime configuration and ordinary governed promotion proposals.
  Reconstructs components through supported configuration-bound runtime recovery, verifies
  exact canonical current IDs and state versions. Not a lower-layer-only commit or artificial
  seeder. No file-based writer changes.
* SQLite calls the public `AgentMemory.remember` with semantic retrieval and recall control
  off, checks every commit, closes/reopens at end and verifies each exact UUID and state
  version through public `history`. The clean run has no midpoint restart, complementing
  the preceding 10k midpoint-restart qualification.
* Wall/CPU segments, final reopen, verification, first/last cProfile samples and total
  **all files** footprint recorded separately. Profiling runs on only the first and last writes
  and first and last verification requests; timing includes sample overhead. This is a sample,
  not a complete call graph.

## Results

| Profile | Main write wall/CPU (s) | Candidate write wall/CPU (s) | Recovered per run | Main/v7 final reopen (s) |
|---|---:|---:|---:|---:|
| Full composition JSON, 1k clean | 31.804 / 31.788 | 19.726 / 19.701 | 1,000/1,000 | .053 / .067 |
| Public SQLite, 10k clean | 30.783 / 30.749 | 35.204 / 35.177 | 10,000/10,000 | 1.573 / 1.788 |

JSON 250-write wall segments main 2.449/5.560/10.570/13.225; candidate
1.583/3.423/6.101/8.618. At the final sampled write, main recorded 1,014
`_canonical_bytes` calls while candidate recorded 14. Remaining candidate
sample time is dominated by whole-substrate snapshot and serialization (about
44ms snapshot in a 71ms profiled write), not repeated journal digest work.
Whole-state growth is still material. This compares two different actual revisions,
not an isolated A/B test of one repair; the previous exact pre/post lower-layer
test independently established the journal validator work reduction.

SQLite per-1k segments remained approximately flat: main 2.726–3.499s,
candidate 3.201–3.931s. No steep public write-path growth observed through clean
10k. Public history verification consumed 83.211/84.945s respectively; first/last
history profiling and source review show that this **separate** read verification
cost comes primarily from per-request full event-list filtering (about 40k
dictionary lookups in the final sampled request). No read-path changes are
proposed in the frozen release candidate. This is a distinct potential backlog
optimization and must preserve the public projection semantics.

The new lifecycle regression (128 distractor writes + 4 targeted ordinary writes)
checks unbudgeted lexical recall and exact public history before/after reviewed
correction, pruning and reviewed current-fact dispute, plus unchanged control.
Then it verifies identical admitted and returned reference lists and canonical
history tuples across close/reopen. 1/1 on each exact source checkout (executed
from the same standalone test); 9/9 selected neighboring existing ordinary
facade, composition and dispute controls on each. The new test is included as
`reference/tests/test_772_public_lifecycle_restart.py` for future replay.
No new production mutation/authority logic; no claim about model-based indexes.

## Reproduction

From each verified checkout with its pinned reference environment, where
`QUALIFY` points to this evidence branch's `qualify.py`:

```sh
PYTHONPATH=reference python "$QUALIFY" --profile composition --count 1000
PYTHONPATH=reference python "$QUALIFY" --profile sqlite --count 10000
PYTHONPATH=reference python /path/to/test_772_public_lifecycle_restart.py -v
```

Existing control commands are the test identifiers shown in the preserved
`controls-*.log` output, executed with `PYTHONPATH=reference python -m unittest -v`.

## Remaining acceptance

The repaired JSON checkpoint path is still not on current main; candidate
integration, full applicable baseline/quality-first gates, independent review
and acceptance remain. Do not close #772 or claim release acceptance from this
diagnostic. The 10k profiles are actual ordinary SQLite writes only, not 10k
JSON composition qualification.

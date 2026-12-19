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

## Supplemental exact-source and midpoint-restart qualification

The original isolated repair branch `claude/eager-dirac-bftkfg` (PR #783) was
verified remotely at `c785af908f88876cd06aca5b4c8477542432a53b`. The original
performance implementation is `83a568618ee5dfe6f07087e24528fc3f3d3e97c8`.
Both are ancestors of the tested integrated candidate, not ancestors of
current main. The existing journal regression suite blob is identical on
the exact branch and integrated candidate (`5685e6d2fb9feedef56e3c0aee10e8ab39ea9882`).
The isolated exact branch was checked out cleanly and its pinned `reference/requirements.txt`
versions verified individually: jsonschema 4.26.0, cryptography 50.0.1,
agent-manifest 0.12.0, agentrust-trace 0.10.0, rfc8785 0.1.4 and pyyaml 6.0.3.
Python 3.12.16 / SQLite 3.55.0. Selected ordinary warm journal validation
scaling, unchanged journal rows, roundtrip, public transaction seam and
identifier progression restart controls passed 10/10 (0.195s), preserving
clean source. Earlier complete historical suite results are not represented
as this run; see `repair-pinned-focused.log` for the exact tests executed.

Candidate-only public full composition at 3k with recovery after write 1500
(`--profile composition --count 3000 --midpoint`) completed in 170.341s wall /
169.871s CPU across the actual write segments (11.767, 33.306, 50.526, 74.741s
per 750 writes), with midpoint recovery 0.079s and final recovery 0.171s.
All 3,000 canonical references and state versions verified after final
recovery; total file footprint 8,204,071 bytes. Final profiled write was
0.177s, including 0.104s whole-state export and 14 canonical-byte calls.
No controlled same-source/hardware-isolated speedup is claimed; the data
still indicates whole-state snapshot growth. No 10k JSON composition claim.

#771 qualification prerequisite is not a speed threshold. Its independently
replayed v3 evaluator adoption (`9961067d020c4f1a1817f222f5a29af76884b4b2`)
provides the separate P0/P1/P2/P3 scorer and exact provenance protocol.
Previously reported Halcyon/Cedarline holdouts had unresolved quality deficits.
Before calling this candidate accepted, execute comparable exact-source
qualified scorecards on frozen independently authored holdouts and document
per-query evidence, temporal applicability, safe abstention, separate
quality/efficiency axes, source/input/scorer identities and independent review.
Do not silently change accepted AMB/LongMemEval gold, treat an old scorecard
as current candidate evidence, claim broader index state equivalence from this
lexical test, or infer quality from an ingestion improvement.

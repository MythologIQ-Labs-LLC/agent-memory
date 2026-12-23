# v7 integration with the #786 erase fix: re-runs at `94cd1760`

**Status: INTEGRATION CANDIDATE, NOT QUALIFIED FOR PUBLICATION.** `authority_effect: none`, `acceptance: not_granted`.
These records supersede the Dec 19-20 v7 integration evidence for the runtime it no longer matches. That evidence
is kept unchanged ([`../SUPERSEDED.md`](../SUPERSEDED.md)).

## What changed

`f3ad193d` fixes a crash: permanently deleting a memory that was pruned before tombstones recorded
`state_version` (a v6 store) raised `KeyError`. Such a tombstone now reads as version 0, as `public_deleted_version`
already reads it. `reference/tests/test_786_v6_pruned_escalation.py` runs the case on a store that v6 code at
`02204983` produced (`reference/fixtures/786-v6-pruned-store/`); it fails before the fix and passes after.

The fix moves one protected blob (`runtime/adapter.py`), so every record pinned to the old runtime was renewed:

| Record | Renewal |
|---|---|
| Runtime Baseline v7 declaration | rerun with `scripts/declare_runtime_baseline_changes.py`; blob `98110886` → `ab83840e`; checker `TRANSITION` |
| v7 lanes (scored, so never edited) | re-frozen before any score as `amb-precisionmembench-retrieval-v7-scope-distinct-v2` and `longmemeval-s-retrieval-parity-v7-successor-v1`; each differs from its predecessor only in id, `frozen_on`, description lead, one `freeze_rationale` entry and the declaration pins |
| MESA formal v5 freeze | second `refreeze` record, runtime tree `975b0941` → `2ca6d48d`, before any run |
| Gauntlet contestant and v2 manifests | re-pinned to `f3ad193d`; pin history keeps `9eb72391` |
| Gauntlet v2 successor qualification | regenerated at `259b5c8a`: both QUALIFIED |
| Gauntlet v7 probe | `../gauntlet-probe-259b5c8a/`: complete, exact top-1 3/3 |
| #644 and #786 security replays (10 declared) | [`644-v7-replays/`](644-v7-replays/), [`security-replays/`](security-replays/): all PASS, case counts and `observations_sha256` identical to the Oct 28 records; `--reexecute` 10/10 VERIFIED |

## Lane runs (GitHub-hosted, at `94cd1760`)

| Row | Run | Result | vs accepted v6 | vs Dec 19 hosted |
|---|---|---|---|---|
| AMB agent-memory (control) | 51431792064 | 15/77, precision 0.1806, recall 0.9535 | 77/77 cases; cross-fact 73/73, 0 limited | 77/77; 73/73 |
| AMB bm25 | 51431797139 | 8/77, precision 0.0536, recall 0.9651 | 77/77 | 77/77 |
| AMB mem0-explicit | 51431801777 | 10/77, precision 0.1049, recall 1.0 | 77/77 | 77/77 |
| LME agent_memory session | 51431805348 | nDCG_any@10 0.878274, recall_all@10 0.892601 | ranked_top, metrics, cross-fact 500/500 | 500/500 |
| LME agent_memory turn | 51431809280 | nDCG_any@10 0.68156, recall_all@50 0.859189 | 500/500 | 500/500 |

Case equality excludes timing only (`retrieve_time_ms`; summary `ingestion_time_ms`, `avg_retrieve_time_ms`). The AMB
summaries differ only in `run_name`; the LongMemEval backend sections differ only in `timing`. The repository's
`scripts/check_cross_fact_attribution.py` gives `{EQUAL: 1000}` (LongMemEval, both planes) and `{EQUAL: 77}` (AMB)
against `-v6`. Comparisons: [`lanes/`](lanes/) (`compare.py` produced `compare-vs-v6-and-dec19.json`).

Imports: AMB run 51434305067. The first LongMemEval import (51434403069) refused the rows: the importer read the
generation only from a trailing `-vN`, so the successor id read as generation 1 and its required cross-fact records
looked undeclared. `8fec7650` makes it parse like the AMB importer; the second import (51434793247) passed.

## Not done here

- Independent review of the protected files is not recorded; acceptance is not granted.
- Runtime Baseline v7 is not published.

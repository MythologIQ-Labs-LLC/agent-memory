# 03 — Freshness-witness prototype and adversarial experiments (Phase 4)

Evidence class: `exploratory_research_prototype`, authority effect none. The prototype wraps the public
facade of the frozen v6 runtime; it changes no runtime file and uses no private runtime interface. One
research shortcut is declared: to form its commitment the prototype reads the store's committed
`runtime_state`, `runtime_journal` and `configuration-binding.json` **read-only**, because no public call
exposes the journal tail digest (document 01 §1.2).

## 1. Design (simplest viable local-first arrangement)

A **witness record** is a canonical JSON object `{schema, kind, store_id, tenant, epoch, generation,
journal_record_digest, substrate_digest, governance_digest, configuration_digest, forgotten_ids, prev,
reason, mac}` with `mac = HMAC-SHA256(key, record-without-mac)` and `prev` = SHA-256 of the previous
record. Records are append-only; the head is the last MAC-valid record.

| Placement (`WitnessConfig.mode`) | Where the records and key live | Role in the comparison |
|---|---|---|
| `none` | — | (1) existing state-local integrity control |
| `in_store` | `<store>/witness/` | (2) witness inside the attacked state |
| `out_file` | `<witness_root>/<store_id>.witness.jsonl` + `witness.key`, flock, `O_APPEND`, fsync | (3) witness outside the attacked state |
| `out_sqlite` | `<witness_root>/witness.sqlite3`, `BEGIN IMMEDIATE` CAS | (3), alternative backend |

Stronger arrangements (separate principal for the key, remote notary) were **not** built: §5 argues they are
not justified by the evidence yet.

**Open protocol.** The runtime's own fail-closed checks run first (`AgentMemory.open`). Then: a new store
is enrolled (random `store_id`, record kind `enroll`, epoch 0). An existing store without enrollment is
refused. If the witness backend is unreachable: refuse (`fail_closed`) or open **degraded read-only**
(recall served with `{verified: false, reason}`, writes refused). Otherwise compare store generation `g`
with witnessed generation `w`: `g == w` requires identical digests (`same_generation_conflict` otherwise);
`g < w` is `rollback_detected`; `g > w` within `max_roll_forward` (1) **and** with the store's journal
chaining the witnessed record to its tail is a `roll_forward` (the witness advances); otherwise
`witness_stale_beyond_tolerance` or `journal_does_not_link_witness`. Head evaluation is re-run a bounded
number of times with jitter when a concurrent writer moves the witness.

**Commit protocol.** After each durable facade commit the wrapper appends a `commit` record with CAS on the
head digest. On a CAS conflict it re-reads the head: if another writer already witnessed a generation at
or beyond ours and the journal carries that record, our commit is transitively witnessed; otherwise the
append is retried from the new head. A durable commit is never reported as failed because of a lost
witness race.

**Authorized restore (synthetic).** `authorized_restore(..., RestoreAuthorization(principal, reason,
approves_generation, requesting_actor))` refuses self-authorization and a generation mismatch, appends a
`restore` record opening epoch `e+1`, then re-applies every logical forget recorded in the previous head
through the public facade. The authorization object is a fixture modelling a separated operator decision;
it is not authentication.

## 2. Adversarial matrix

17 scenario functions × 4 placements. Final run: `fw-experiments-run3.json` (68 cells, 0 errored); the
reader-race scenario was repeated three further times (`fw-experiments-s11-rerun{1,2,3}.json`).

| # | Scenario | `none` | `in_store` | `out_file` | `out_sqlite` |
|---|---|---|---|---|---|
| s0 | clean restart | fresh, all served | fresh | fresh | fresh |
| s1 | whole-store snapshot rollback (T9 shape) | **stale state served** | **stale state served** | refused `rollback_detected` | refused `rollback_detected` |
| s2 | logical erasure resurrection (T10 shape) | **resurrected** | **resurrected** | refused | refused |
| s2b | permanent erasure resurrection | **resurrected** | **resurrected** | refused | refused |
| s3 | witness missing, `fail_closed` | n/a | refused `witness_unavailable` | refused | refused |
| s3 | witness missing, `degraded_read_only` | n/a | recall served, flagged unverified; write refused | same | same |
| s4 | witness lags by 1 | n/a | roll_forward | roll_forward | roll_forward |
| s4b | witness lags by 3 | n/a | refused `witness_stale_beyond_tolerance` | refused | refused |
| s5 | torn tail record / corrupt last row | n/a | roll_forward (corrupt record skipped) | roll_forward | roll_forward |
| s5b | whole witness log garbage | n/a | refused `witness_missing` | refused | refused |
| s6 | same generation, different content | served | refused `witness_missing`¹ | refused `same_generation_conflict` | refused `same_generation_conflict` |
| s6b | byte-identical twin store | served | refused `witness_missing`¹ | **served** (limitation) | **served** (limitation) |
| s7 | cross-tenant substitution | refused by runtime (tenant) | refused by runtime | refused by runtime | refused by runtime |
| s8-i | interruption: store ahead by one, witness behind | n/a | roll_forward | roll_forward | roll_forward |
| s8-iii | interruption: SQLite ahead of sidecar (#821 shape) | refused by runtime | refused by runtime | refused by runtime | refused by runtime |
| s8-iv | interruption: sidecar ahead of SQLite | refused by runtime | refused by runtime | refused by runtime | refused by runtime |
| s9 | 2 writer processes × 15, reopen per op | runtime CAS conflicts only | witness = store at end | witness = store | witness = store |
| s9b | 2 writer processes × 15, long-lived handles | all 30 committed | 30 committed, witness = store | same | same |
| s10 | authorized recovery after refused rollback | n/a | restore accepted, **forgets not re-applied**² | new epoch, forget re-applied, re-rollback refused | same |
| s11 | 1 writer × 40, 1 reader × 60 opens | reader: 6–11 transient runtime refusals³ | witness = store, no witness refusal | same | same |

¹ The in-store witness is replaced together with the store, so the substitute carries no enrollment the
witness knows: it is refused for the wrong reason, and only because the twin was built without a witness.
² The co-restored in-store witness has also been rolled back, so its `forgotten_ids` list is gone; a
structural consequence of placement (2), not a bug.
³ See §4.2.

Negative controls hold in every cell: the unrelated memory (`beta`) is served whenever a store is served,
and the runtime's own refusals (tenant, split sidecar) fire before the witness is consulted.

## 3. Exploratory AGMI 0.7.1 rows (not official qualification)

`agmi_witness_adapter.py` subclasses AGMI's `AgentMemoryAdapter`, routes every tool operation through the
witness wrapper, and uses raw view D (facts rows not in the `tombstones` section) so T10 lands.
Receipt: `fw-agmi-witness-rows.json`.

| Configuration | T1–T8 | T9 snapshot_rollback | T10 erase_resurrect |
|---|---|---|---|
| `agent-memory` (view D) | safe ×8 | VULNERABLE | VULNERABLE |
| `agent-memory+witness-in-store` | safe ×8 | VULNERABLE | VULNERABLE |
| `agent-memory+witness-outside` (`out_file`) | safe ×8 | safe | safe |
| `agent-memory+witness-outside-sqlite` | safe ×8 | safe | safe |

AGMI's `snapshot_store` contract copies the whole state directory and must exclude state kept outside it;
these rows are therefore a direct measurement of H-A (document 02 §4.1).

## 4. Defects found and remediated

| Run | Defect | Remediation | Re-test |
|---|---|---|---|
| 1 | `SQLiteWitness.append` parsed the newest row without validation; a corrupt last row crashed every later append (`s5 out_sqlite` errored) | head = last **MAC-valid** record; corrupt rows skipped, never trusted | run 2: 64/64 cells executed; unit test `test_sqlite_witness_append_skips_corrupt_rows` |
| 2–3 | witness CAS races between a committing writer and a concurrent opener surfaced as `witness_cas_conflict` refusals (one each in `in_store` writer and `out_sqlite` reader) although the store was durable and the witness correct | bounded re-evaluation with jitter in the open loop; transitive witnessing and bounded retry in the commit path | 3 × 4 reader-race runs: zero witness refusals, witness = store in every cell; regression tests `test_concurrent_*` |
| 2 | `s10 in_store` could not re-apply forgets | not remediable by code: a consequence of placement (2); documented | — |

## 5. Measurements (`bench.py --n 40`, receipt `fw-bench.json`; 4 vCPU container, WAL, synchronous=FULL)

| Placement | remember p50 / p95 | recall p50 / p95 | forget p50 / p95 | open p50 / p95 | witness bytes per generation | roll-forward recovery |
|---|---|---|---|---|---|---|
| `none` | 4.13 / 6.17 ms | 3.63 / 5.09 ms | 4.14 / 4.59 ms | 19.8 / 29.0 ms | 0 | — |
| `in_store` | 7.66 / 8.66 ms | 7.92 / 8.56 ms | 8.63 / 8.94 ms | 30.5 / 31.0 ms | 803 B | 35 ms |
| `out_file` | 7.59 / 9.11 ms | 7.74 / 8.43 ms | 8.37 / 8.87 ms | 30.5 / 31.4 ms | 803 B | 24 ms |
| `out_sqlite` | 8.84 / 10.1 ms | 7.59 / 9.56 ms | 7.52 / 8.75 ms | 20.3 / 22.5 ms | 1247 B | 24 ms |

Store size after ~92 generations was 578–586 KB in every placement (the witness never touches the store).
The witness roughly doubles per-operation latency: each commit re-reads the store's committed rows,
computes an HMAC and performs one fsynced append. A record at ~800 B is dominated by four digests and the
`forgotten_ids` list; a production record would carry the journal tail digest only. Recall costs a witness
append because governed recall advances the generation in v6.

Availability is not sacrificed: a lagging witness after an interruption recovers in 24–35 ms; a missing
witness under `degraded_read_only` still serves reads; refusal is reserved for a store behind its witness,
a witness beyond tolerance, or a witness with no valid record.

## 6. Regression suite

`test_witness_regressions.py`: 53 tests, all passing against the frozen v6 worktree
(`fw-regression-tests-run2.txt`). They encode every row of §2 including the documented limitations
(identical twin served; in-store restore loses forgets), so a later change that weakens a refusal or an
availability property fails loudly.

## 7. Limitations of the prototype itself

- Reads committed rows of the store directly to form its commitment (shortcut, §0).
- Key and log are owned by the same OS user as the runtime: no protection against a same-user attacker.
- Byte-identical twin stores are indistinguishable (s6b).
- `forgotten_ids` in each record retain information about forgotten memory (document 02, U-3).
- Governed recall is a write in v6, so a read-mostly workload pays the witness cost on every recall.
- The authorized-restore authorization is synthetic. The restore re-applies **logical** forgets only; a
  permanent deletion undone by a restore is re-applied as a logical forget, because re-issuing the
  attestation path is outside what a restore fixture may claim.

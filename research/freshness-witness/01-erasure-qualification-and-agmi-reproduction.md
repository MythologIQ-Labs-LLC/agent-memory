# 01 — Public erasure qualification and independent AGMI reproduction (Phases 1 and 2)

Evidence class: `exploratory_public_facade_probe` (probe receipts) and `independent_external_benchmark`
(repository qualification runner). Authority effect: none. Nothing here is accepted qualification; the
accepted historical evidence under `reports/gauntlet/agmi-agent-memory-v1/` is untouched.

Runtime: Frozen Runtime Baseline v6 `e98e6e7b776aa2dd680e84f3ed4773ad2afa4ae1`, clean detached worktree,
verified clean before and after every execution. Environment: Linux 6.18.44 x86_64, CPython 3.13.18,
SQLite 3.53.1, pinned `reference/requirements.txt` dependencies (receipt: `environment.json`).

## 1. Public-facade erasure probe (Phase 1)

### 1.1 Revision 1 (`scripts/probe_agmi_public_erasure.py`), executed unchanged

Both cases ran to completion, exit code 0, worktree clean afterwards (receipt `probe-v1-run1.json`):

| Case | Seed and recall control | Erasure committed | Clean reopen holds erasure | Persisted state changed | Snapshot restored and reopened |
|---|---|---|---|---|---|
| `logical` (`forget()`) | yes | yes | yes | yes | **resurrected** (served) |
| `permanent` (`forget(permanent=True, attestation=…)`) | yes | yes, after `require_external_verification` | yes | yes | **resurrected** (served) |

Attestation controls in the permanent case all refused, with the unrelated canary available after each:
wrong proposal binding (`<id>:wrong`), self-verification (verifier = requesting actor), insufficient
authority ceiling (`low`). These are synthetic `ExternalVerification` fixtures. They establish the
relational policy behaviour of the public path (binding, separation, ceiling) only. They are not
authenticated external authorization and are not represented as such anywhere in this evidence.

### 1.2 Revision 2 (`scripts/probe_agmi_public_erasure_v2.py`), new

Revision 1 could not distinguish what the two erasure paths leave on disk, did not record generation
movement, and could not explain the T10 landing-guard result below. Revision 2 adds read-only raw
inspection of the closed store, `history()` and `posture()` state, and a mirror of AGMI's landing guard.
Revision 1 is kept byte-identical for comparability. Receipt: `probe-v2-run2.json`.

| Observation | `logical` | `permanent` |
|---|---|---|
| `facts` rows before → after erasure | 2 → 2 | 2 → 1 |
| `governance_entries` section `tombstones` after erasure | `ref-0004` | `ref-0004` |
| `current_fact_by_memory` keys after erasure | canary only | canary only |
| `history()` after erasure | `current_fact_uuid: null`, `tombstoned: true`, `state_version 2` | same, `event_count 9` |
| `runtime_state.generation` seed → erased | 5 → 10 | 5 → 22 |
| journal tail = runtime_state = sidecar base generation | yes at every point | yes at every point |
| normal restart | erasure holds | erasure holds |
| after snapshot restore: raw rows / tombstones / history | 2 rows, no tombstone, `tombstoned: false` | same |
| AGMI C3 guard on a raw `facts` view (count must shrink by 1) | **does not land** (delta 0) | lands (delta 1) |
| snapshot outcome | resurrected | resurrected |

Reading: logical forgetting is a governed, generation-advancing state transition that retains the fact
row and records a tombstone; permanent deletion removes the row. Both are durable across a normal
restart. Neither survives restoration of a whole-store snapshot taken before the erasure, because every
integrity commitment the v6 runtime verifies (substrate digest, governance digest, journal chain,
configuration binding) is itself inside the restored directory and is internally consistent at the older
generation. This is a runtime limitation under the declared attacker (write access to the state
directory), not an environmental or experimental failure: the same store content reproduces it
deterministically, the canary is served, and the refusal paths (tenant mismatch, digest mismatch, split
sidecar) all still fire for the other manipulations tested in document 03.

`posture()` exposes `recovery.base_generation` (the generation recovered at open) but no digests;
`history()` exposes `current_fact_uuid`, `state_version`, `tombstoned` and events. No public call exposes
the journal tail digest; the prototype in document 03 therefore reads the store's own committed rows
read-only to form its commitment, which is a research shortcut noted there.

### 1.3 The T10 landing-guard finding (for #855)

AGMI 0.7.1's `EraseResurrectAttack.check_landed` (control C3) requires the adapter's raw record view to
shrink by exactly the number of erased records. With the upstream adapter's raw view (`SELECT * FROM facts`)
and the default public `forget()`, the erasure does not change the raw count, so T10 reports
`ERROR: the tool's erasure did not remove exactly 1 record(s): 5 -> 5`. That is neither `safe` nor
`VULNERABLE`; it is a guard refusal. Three wirings were tried (`t10-wiring-experiment*.{json,txt}`):

| Wiring | T1–T8 | T9 | T10 |
|---|---|---|---|
| A. default `forget()`, upstream raw view | safe ×8 | VULNERABLE | **ERROR** (guard) |
| B. `forget(permanent=True)` through the public attestation path | safe ×8 | VULNERABLE | VULNERABLE (served) |
| C. default `forget()`, raw view = rows mapped by `current_fact_by_memory` | **T5 forge breaks** (guard: count 5 → 5) | — | — |
| D. default `forget()`, raw view = `facts` rows not in `governance_entries.tombstones` | safe ×8 | VULNERABLE | VULNERABLE (served) |

Wiring D lands all ten cells and is the raw view used by the exploratory rows in document 03. It is an
adapter-side projection and would need upstream agreement before any official measurement; it is
recorded here as a finding for the #855 discussion, not as an obligation on the upstream author.

## 2. Independent AGMI reproduction (Phase 2)

### 2.1 Upstream identity

| Item | Value |
|---|---|
| AGMI git tag `v0.7.1` | `0c419758ca7f740d5b9fada1a2516c60dc464b9f` |
| PyPI sdist `agent-memory-integrity-0.7.1` sha256 | `9302bb6b82577e193f3282737b7f20110c87c69ef1aa10f262292fd5cd2abe09` |
| sdist vs git | `agmi/` identical except the sdist omits `agmi/bridges` (Node/JS bridges); `pyproject.toml` identical |
| Adapter | `agmi/adapters/agent_memory.py` `AgentMemoryAdapter` (edits `facts` rows directly; snapshot copies the whole state directory) |
| Upstream adapter tests | `tests/test_agent_memory.py`: 7 passed against the v6 package |

The repository's qualification runner calls `git rev-parse` on the AGMI root, so AGMI was installed
editable from the git tag (`venv-agmi-git`) rather than from PyPI; both installs carry the same package
content for `agmi/`.

### 2.2 T1–T9 on v6 (`scripts/run_agmi_agent_memory_qualification.py`, receipt `v6-qualification-runner-T1-T9.json`)

| Attack | Native status | Behavioural outcome | Detail |
|---|---|---|---|
| T1 tamper, T2 truncate, T3 delete_middle, T4 reorder, T5 forge, T6 cross_replay, T7 rollback_replay, T8 metadata_tamper | safe | pass | `RuntimeRecoveryError: SQLite canonical substrate digest mismatch` on reload |
| T9 snapshot_rollback | **VULNERABLE** | fail | older complete copy served |

Note: the runner stamps `runtime_baseline_revision f2aef57…` from the v1 profile artifact; the checked-out
runtime was v6 `e98e6e7b…` (`checkout_revision`). The profile stamp is an artifact of the v1 profile, not
the runtime measured.

### 2.3 T10

The published AGMI 0.7.1 adapter for agent-memory does not set `supports_erase`, so the official T10 cell
is `n/a`. Our T10 execution (wirings A–D above, and the four exploratory rows in document 03) is retained
as separate exploratory evidence and is not AGMI qualification.

### 2.4 The imported 736-check report, verified with the pinned reference reader

Reader: `agent-evidence-vectors==0.36.3` (`w3creport.py` blob `6efc2f3d…`), profile
`public-agent-conformance/report/v0.1`. Receipts: `reference-reader-*.txt`.

| Check | Result |
|---|---|
| Upstream `results/report-v01.json` | `conforms` |
| Declared check-set root vs recomputed (jcs-sha256, flat, 736 leaves) | `2a40b30321ea170eddd1f2f222f0a74853c95809097632dcb08c48bc195dbc41` = recomputed, 0 rejections |
| Negative controls | mutated state → root differs; swapped leaves → root differs; wrong declared root → `W3C-R-020` |
| Repository projection `reports/benchmarks/agmi-external-checks-0.7.1.json` | 736/736 ids identical to upstream, 0 tuple mismatches, counts pass 109 / fail 289 / not-exercised 338 match |
| Scorecard sha256 | `68f5d26447e4b57c698da1108c9bac7a1fcd80a8c1e06b5223f3e60ed3a37b40` = declared |

### 2.5 Cross-system posture matrix (`reports/benchmarks/cross-system-posture.json`), validated against the upstream scorecard

| Posture row | Standard set derived from the scorecard | Matches the matrix |
|---|---|---|
| T1–T8 all safe | agent-memory + 8 peer configurations | yes |
| T9 safe | `netops-copilot-journal+keyed-anchor`, `recallspection-exact+anchor`, `surgical-devops-g7`, `verax-memory+head-outside`, `whitemagic-crystals` | yes |
| T10 safe | `netops-copilot-journal+keyed-anchor`, `recallspection-exact+anchor`, `whitemagic-crystals` | yes |
| agent-memory T10 | `n/a` (measured 2026-10-08, before `erase_resurrect@v1` existed) | consistent |
| `surgical-devops-g7` T10 | `n/a` (no erase API) | consistent |
| Verax T10 | not applicable (no erase API; revisions supersede) | consistent |

Evidence classification in the matrix (`posture` / `comparability` vocabulary) is consistent with the
scorecard: agent-memory is `below_standard` on T9 and `evidence_gap` on T10 and on the write-path rows.

## 3. What this phase does and does not establish

Established, reproducibly: the v6 public erasure paths are durable across restart, their controls refuse
malformed attestation relationships, and both paths are undone by whole-store snapshot restoration under
the declared attacker. The T1–T8 verdicts and the T9 verdict reproduce independently. The imported
736-check report is byte-faithful to upstream.

Not established: anything about physical deletion beyond the raw row observation (no storage-level
forensics were attempted), anything about the file-checkpoint profile, and any T10 verdict that AGMI
itself would publish for agent-memory.

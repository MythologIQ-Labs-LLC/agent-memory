# 02 — Comparative integrity architectures (Phase 3)

Source-level comparison of the five peer implementations benchmarked in the AGMI 0.7.1 scorecard with
Agent Memory v6's integrity mechanisms. Every claim is graded:

- **[V]** verified source observation (file:line cited in the preserved audit notes, spot-checked by me);
- **[R]** experimentally reproduced in this research (document 01 or 03);
- **[H]** architectural hypothesis, stated as such;
- **[U]** unresolved question.

Peer audits were produced read-only by subagents from pinned checkouts and spot-checked against source;
the condensed notes with line citations are preserved in `reports/research/freshness-witness/peer-audits/`.

## 1. Pinned implementations and licences

| System | Revision | Licence | Note |
|---|---|---|---|
| Agent Memory v6 | `e98e6e7b776aa2dd680e84f3ed4773ad2afa4ae1` | repository licence | SQLite runtime, public facade |
| WhiteMagic Memory Crystals `crystal_client.py` | `273b177b5c59eb3148b721a85683ab929041d246` (file sha256 `e44b13f2…fe9`) | MIT | |
| ExactMemory / Recallspection core 3.2.0 | `c62ef7ada64928418a7e5d3251a6b65d005599b6` | **contradictory**: `LICENSE` is Apache-2.0 text; README badge and `pyproject` say AGPL-3.0 [V] | corrects the earlier #574 note, which recorded one licence only |
| Verax `@verax-ai/body` 0.8.2 | git `5de6587d9b6e6e380fb9340cd2fa8dd6b80dabc3`; npm tarball sha256 `855a9054…ed92` (same mechanism in `dist/`) | Apache-2.0 | |
| Surgical DevOps G7 2.6.0-rc.6 | `f267cf38b0ac321b6361602973b4d34b5c043e1c` | MIT | Node |
| NetOps Copilot 0.2.0 | `bd7337cd978f3e15d0740713e95592340e78a58b` | MIT | |

## 2. Agent Memory v6 mechanisms, as read in the frozen source [V]

- **Generation counter** in `runtime_state` (singleton), advanced by every governed operation, including
  governed recall; writers compare-and-swap on the observed generation (`RuntimeCheckpointConflict`).
- **Canonical substrate digest** (`bmerkle-v1`) over row hashes with bucketed digests; recomputed and
  compared on open (`verify_recorded_state_digest`).
- **Governance commitments** (`gsect-v1`) over governance sections (current mapping, tombstones, scope,
  state versions) with a hash-chained `governance_log`.
- **Hash-linked journal** (`runtime_journal`, one record per generation, `previous_record_digest` →
  `record_digest`), with `runtime_state.journal_record_digest` binding the tail.
- **Configuration binding** sidecar `configuration-binding.json`, written after the SQLite COMMIT
  (`_atomic_json_write`), verified on open; the split window is #821.
- **Open-time verification** performs its reads as separate autocommit statements (`isolation_level=None`,
  WAL) outside a read transaction [V]; consequences in §4.3.

All of these live inside the state directory. None is keyed. Nothing outside the directory holds a
commitment to the latest generation.

## 3. Per-dimension comparison

Legend for placement: *inside* = within the directory AGMI snapshots; *outside* = elsewhere on the same
host; *same user* = readable and writable by the OS user running the tool.

### 3.1 Independent freshness anchor

| System | Anchor | Placement | Keyed | Missing anchor | Stale anchor (behind store) | Anchor ahead of store |
|---|---|---|---|---|---|---|
| Agent Memory v6 | none | — | — | — | — | — |
| WhiteMagic | `commitment.json` (ed25519-signed set commitment incl. erasure digest) | outside, `$XDG_STATE_HOME/whitemagic/anchors/…` [V] | yes, seed in anchor dir, same user | refuse (`require_anchor=True`) or silently unanchored | refuse forever (revision mismatch) [V] | refuse (count/revision/digest) |
| ExactMemory +anchor | adapter `_FileAnchor` `{max_version, chain_hash, container_hash}` [V] | outside (adapter) | no | check skipped [V] | passes (only `max_version <` compared) [V] | refuse |
| Verax +head-outside | signed head `{seq,lastHash,stateDirHash}` | `VERAX_MEMORY_HEAD_DIR` else keys dir | yes, ed25519 record key | unavailable → halt [V] | head older than chain → **auto-rewritten** [V] | unavailable → halt |
| SDO G7 | witness `current.json` + signed PREPARED/COMMITTED events | sibling witness root, outside G7 root [V] | yes, ed25519 | throw, never reconstructed | "newer than its committed witness" refuse | storeRoot mismatch refuse |
| NetOps +keyed-anchor | `{epoch,seq,head,mac}` HMAC over store id | `NETOPS_JOURNAL_ANCHOR_DIR` | yes, HMAC key file | treated as **fresh epoch 0** [V] | refused if ≥2 ahead; one-ahead tolerated [V] | refuse |
| Prototype (doc 03) | HMAC-chained record log | `out_file` / `out_sqlite` outside; `in_store` control | yes, HMAC key beside the log | `fail_closed` refuse or `degraded_read_only` [R] | roll-forward if lag ≤ 1 and journal links, else refuse [R] | `rollback_detected` [R] |

Cross-cutting [V]: every peer that is `safe` on T9/T10 keeps an authenticated or at least separately
stored head **outside the directory AGMI snapshots**. AGMI's `snapshot_store` contract requires the copy
to exclude state the tool keeps outside the store, so the verdict is, by construction, a verdict about
where the head lives. [R]: the prototype reproduces exactly this: the same witness logic inside the store
serves rolled-back state and resurrects erasures; outside the store it refuses both.

### 3.2 Authenticated state commitments

| System | What the anchor commits to | Same-generation substitution detected |
|---|---|---|
| WhiteMagic | ordered crystal ids digest, head id, erasure count and sorted erased-id digest, revision [V] | yes (digest) |
| ExactMemory +anchor | `max_version` only is compared [V] | **no** [V] |
| Verax | `lastHash` at `seq`, bound to canonical state-dir path only [V] | yes, but a same-path copy with its own head passes (documented in its threat model) |
| SDO G7 | `storeRoot` (SHA-256 over all fingerprint/commitment pairs), workspace identity (dev, inode, birth time) [V] | yes |
| NetOps | head hash at seq, HMAC over store id = SHA-256 of resolved path [V] | yes |
| Agent Memory v6 | all commitments inside the store | n/a (no outside anchor) |
| Prototype | journal tail digest, substrate digest, governance digest, configuration digest, forgotten ids, store enrollment nonce, tenant | yes for differing content [R]; **no** for byte-identical twins [R] |

### 3.3 Erasure-aware state verification

| System | Erasure API | Erasure visible to the anchor |
|---|---|---|
| WhiteMagic | `erase()` tail or id+descendants (interior refused) [V] | yes: erasure count and erased-id digest in the signed commitment |
| ExactMemory | `delete()` tombstone, bumps `max_version` [V] | indirectly (version only); tombstone keeps the key in plaintext [V] |
| Verax | none (revisions supersede, prior object unlinked) [V] | n/a |
| SDO G7 | none (CONSUME replaces CLAIM; store never shrinks) [V] | n/a |
| NetOps | `reset()` whole directory only; anchor epoch+1 [V] | yes, as an epoch bump |
| Agent Memory v6 | `forget()` tombstone (row retained) and `forget(permanent=True, attestation)` (row removed) [R] | commitments change inside the store only [R] |
| Prototype | passes through the facade; records `forgotten_ids` in each witness record [R] | yes; used to re-apply forgets after an authorized restore [R] |

### 3.4 Crash consistency and atomic publication

| System | Write order | Crash between store commit and anchor write | Repair path |
|---|---|---|---|
| WhiteMagic | crystals.json → (erasures.json) → anchor, each atomic rename, no dir fsync [V] | refuses forever (revision mismatch) [V] | none [V] |
| ExactMemory | container → log (flock) → anchor [V] | passes silently (version-only check) [V] | none |
| Verax | object (fsync, rename, dir fsync) → commit line (fsync) → head → unlink prior [V] | head older → **auto-rehead at open** [V]; object without commit → halt | `verax memory rehead` |
| SDO G7 | witness PREPARED → envelope → COMMITTED + pointer, fsync and dir fsync throughout [V] | every read throws "outstanding PREPARED transition" [V] | none (no ABORTED writer, no CLI) [V] |
| NetOps | journal line (no fsync) → anchor (rename, no fsync) [V] | tolerated by the one-ahead rule [V] | none for the reset window |
| Agent Memory v6 | SQLite COMMIT (synchronous=FULL, WAL) → sidecar rename [V] | refuses (`configuration binding does not match recovered base checkpoint`) [R, s8] | none in v6; #821 candidate moves the binding into the transaction |
| Prototype | facade COMMIT → witness append (fsync) | store ahead by one with a linking journal → roll-forward [R]; beyond tolerance → refuse [R] | authorized restore (synthetic) |

### 3.5 Concurrent writer conflicts

| System | Mechanism | Observed or inferred failure |
|---|---|---|
| WhiteMagic | none (non-monotonic guard against anchor read at op start) [V] | two appenders reading N → permanent mismatch or lost append [H, from source] |
| ExactMemory | flock on a temp file; log flock after `prev_hash` read [V] | fork race on the chain [H] |
| Verax | in-process per-tenant locks; cross-process `ledger.lock` O_EXCL with pid staleness [V] | single writer by design |
| SDO G7 | CAS on witness state + O_EXCL PREPARED event; per-fingerprint O_EXCL lock without stale reclamation [V] | contention denied explicitly |
| NetOps | none [V] | duplicate seq → permanent refusal [H] |
| Agent Memory v6 | generation CAS inside `BEGIN IMMEDIATE` [V] | conflicts surface as `RuntimeCheckpointConflict` [R]; **open-time torn reads** surface as transient `RuntimeRecoveryError` on a concurrent *reader* [R, s11] |
| Prototype | witness CAS on head digest (flock / `BEGIN IMMEDIATE`) with bounded re-evaluation and transitive witnessing [R] | no refusal surfaced in 3 × 4 reader-race runs after remediation [R] |

### 3.6 Key custody and rotation

No peer rotates its anchor key [V]: WhiteMagic rotates the data KEK only and the verifier requires the
exact public key; Verax has no rotation code path and its doctor warns when the keys dir is inside the
state dir; SDO recognises `ROTATING` but has no procedure; NetOps and ExactMemory have no key id. In every
peer the private key or MAC key is readable by the same OS user that runs the tool, so "keyed" buys
integrity against a store-directory writer only, not against a same-user attacker [V]. The prototype is in
the same position by design (stated limitation).

### 3.7 Authorized historical restoration

None of the five peers has an authorized restore path [V]. The available operator options are: disable the
anchor (WhiteMagic `require_anchor=False`), re-sign the head at the chain tip (Verax `rehead`, which also
happens automatically when the head lags), copy a matching anchor by hand (NetOps, ExactMemory, inferred),
or restore the witness and store together (SDO, inferred). None records who authorized the restore. The
#821 candidate's advisory witness documents "remove `generation-witness.json`" as the operator remedy. The
prototype's `authorized_restore` (synthetic authorization, new epoch, re-applied forgets, refusal of
self-authorization) is the only arrangement in this comparison that records the restore as an event and
preserves prior erasures across it [R].

### 3.8 Offline operation, availability and recovery trade-offs

All six systems operate fully offline (WhiteMagic's network paths are optional push/pull; Verax fetches
JWKS unless pinned) [V]. Availability postures differ sharply [V]: WhiteMagic and SDO refuse forever after
a crash in their publication window; Verax halts the whole body on any integrity result until an operator
resumes; NetOps resets to a fresh epoch when the anchor is missing (fails open on freshness); ExactMemory
skips the check when the anchor is missing (fails open). The prototype is the only arrangement with an
explicit degraded-read-only mode that keeps unrelated memory readable while refusing writes [R].

## 4. Architectural hypotheses and unresolved questions

### 4.1 Hypotheses

- **H-A. Placement, not cryptography, decides T9/T10.** An unkeyed high-water mark outside the snapshot
  boundary defeats whole-store rollback by a store-directory writer; a keyed one inside does not.
  Supported by [V] for all peers and [R] for the prototype's `in_store` versus `out_*` cells. The #821
  candidate's `generation-witness.json` is inside the directory, so under AGMI's whole-directory snapshot
  it would not change the T9/T10 verdict (its own residuals say "the whole directory rolled back" is open) [V].
- **H-B. Journal linkage makes bounded roll-forward safe.** Accepting a store that is one generation
  ahead of the witness is sound only when the store's journal chains the witnessed record to its tail;
  without that check a stale witness could be "rolled forward" onto a substituted store. Supported by [R]
  (s4, s5, s8) and by the opposite failure in Verax's unconditional re-head [V].
- **H-C. A restore protocol is a prerequisite for deploying any freshness anchor.** Every peer without one
  either refuses forever or lets the operator silently disable the check. Supported by [V] and [R] (s10).
- **H-D. Same-user key custody adds little over an unkeyed outside mark against the AGMI attacker, and
  nothing against a same-user attacker.** The HMAC in the prototype protects against a writer that can
  reach the witness directory but not the key; whether that attacker exists in any real deployment is
  question U-2.

### 4.2 Unresolved questions

- **U-1.** Is there a deployment of Agent Memory in which the state directory is writable by a party that
  cannot also write a sibling directory under the same user? If not, H-A buys AGMI parity without a
  change in the real security boundary, and the recommendation in document 04 must say so.
- **U-2.** Should the witness key (if any) be held by a different principal (separate OS user, agent, or
  hardware), and does doctrine (docs/31 recovery, docs/29 tenancy) allow a second principal on the open path?
- **U-3.** Does a per-generation witness record leak? The prototype records `forgotten_ids` so a restore can
  re-apply erasures; that list is itself retained information about forgotten memory (docs/28 tombstones).
- **U-4.** How should the F8a open-time torn read (§3.5, s11) be closed: one read transaction around
  recovery, or retry-on-refusal at the facade? The #821 review acknowledged it as pre-existing.
- **U-5.** For byte-identical twin stores (deterministic ids and clock) any commitment-based scheme is
  blind; is twin substitution a realistic attack, or only an artifact of deterministic fixtures?

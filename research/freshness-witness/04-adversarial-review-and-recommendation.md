# 04 — Adversarial review and integration readiness (Phase 5)

This document is the owner-facing conclusion of the track. It is conservative on purpose: it states what
the evidence supports, what it does not, and what should happen before any production decision. It
recommends; it does not accept, promote or qualify anything.

## 1. What the evidence establishes

| Claim | Basis | Grade |
|---|---|---|
| v6's two public erasure paths are durable across normal restart and refuse malformed attestation relationships | probe v1 and v2 receipts | reproduced |
| Both paths are undone by restoring a whole-store snapshot taken before the erasure; the restored store passes every v6 integrity check | probe v1/v2, qualification runner T9, exploratory T10 rows | reproduced |
| The cause is placement: every commitment v6 verifies lives inside the directory that is restored | source reading, s1/s2 `none` vs `out_*` | verified + reproduced |
| A witness **inside** the store, keyed or not, does not help against whole-store rollback | s1/s2/s2b `in_store`, exploratory AGMI row | reproduced |
| A minimal witness **outside** the store (one record per generation, HMAC-chained, bounded roll-forward) refuses rollback and resurrection, keeps unrelated memory available, recovers from interruptions, survives concurrent writers and readers, and supports an audited restore | s0–s11, 53 regressions, 3 reader-race reruns | reproduced |
| The cost is roughly 2× per-operation latency and ~0.8–1.2 KB per generation in this prototype | bench | measured |
| AGMI 0.7.1 cannot measure T10 for agent-memory's default `forget()` with its published raw view (guard ERROR); a tombstone-excluded view or permanent deletion lands | t10 wiring A–D | reproduced |
| The v6 open path can transiently refuse a concurrent reader while a writer commits (torn multi-statement read) | s11, source reading of `recover()` and `isolation_level=None`; acknowledged as F8a in the #821 review | reproduced |

## 2. Attacker capabilities that remain outside the boundary

1. **Same-user host attacker.** Anyone who can write the witness directory and read the key (or simply
   delete the witness, since a deleted witness is a `witness_missing` refusal, not an acceptance, but under
   `degraded_read_only` it is unverified service) is outside the boundary. All five peers share this limit.
2. **Witness-directory writer without the key.** The HMAC prevents forging records; deleting or truncating
   the log is a denial of service that the restore protocol must answer (U-2 in document 02).
3. **Byte-identical twin substitution.** Indistinguishable by any commitment scheme (s6b).
4. **Attacks through the facade itself** (AGMI W1–W6) were not studied here; the posture matrix records them
   as an evidence gap.
5. **The file-checkpoint profile** was not studied.
6. **Privacy of the witness.** Record contents (`forgotten_ids`, digests) are retained outside the store
   and outside the deletion machinery.

## 3. Relationship to #821 and the frozen candidate `e88bced2`

The #821 candidate (frozen runtime `e88bced24157d668179882f63e921ea569df1d51`, lineage #805 → #815 → #816 →
#821, independent review PASS at `d0d2a97c` then CHANGES REQUIRED for R-1, repaired at `e88bced2`, pending
re-qualification per the issue thread) does two things relevant here, read from its source:

- it moves the configuration binding **into the generation's SQLite transaction**, closing the split that
  s8-iii/iv reproduce on v6; and
- it adds an **advisory, unkeyed `generation-witness.json` inside the store directory**, written after
  COMMIT, which refuses a database behind it or with a disagreeing journal, with the operator remedy
  "remove the witness to accept a deliberate restore".

Consequences for this track:

- #821's witness closes **database-only** rollback and the crash window. It does **not** change the AGMI
  T9/T10 verdicts, because AGMI restores the whole state directory and the witness travels with it; the
  candidate's own residuals list "the whole directory rolled back" as open. H-A in document 02 is the same
  statement from the other side.
- #821's design decisions are confirmed by this research independently: read the witness before the
  database (our open order), accept a lagging witness (our roll-forward), verify journal continuity at the
  witnessed generation (our `links_forward`), never repair on open. Two points where the prototype goes
  further are worth carrying into any successor: a bounded tolerance with journal linkage instead of
  unbounded lag acceptance, and a recorded restore event instead of file removal.
- #821's F8a residual and our s11 are the same defect. It is pre-existing and availability-only; it belongs
  to the runtime, not to a witness.
- The R-1 class of defect (concurrent writers publishing an empty witness via a shared temp path) was
  anticipated in the prototype by `O_APPEND` + flock (file) and `BEGIN IMMEDIATE` (SQLite); our run-2/3
  CAS race is the analogous availability hazard in an append-only design and was remediated.

**Ordering.** A production freshness witness should be designed as a successor to #821, not alongside it:
#821 fixes the transaction boundary the witness must observe (one committed unit including the binding),
and its in-store witness file is the natural place to be *moved or mirrored* outside the directory. Building
an outside witness on v6 first would have to re-implement the binding observation and would then be
reconciled with #821's row. The obligation that precedes any production witness is therefore the
integration decision on #821 (owner authorization for the Runtime Baseline successor declaration, as its
thread already records).

## 4. Compatibility with doctrine

- **Fail closed, never repair on open** (docs/31, #821 required outcome): the prototype's open path writes
  only a roll-forward record to the *witness*, never to the store, and only when the store's own journal
  proves continuity. A production design must decide whether even that write is acceptable at open time or
  should be deferred to the first governed operation.
- **Authorized recovery must preserve deletion obligations** (docs/31, docs/28): `authorized_restore`
  re-applies recorded logical forgets under a new epoch. That is the one capability no peer has and the
  one that makes an outside witness operable rather than a permanent refusal.
- **Governed authority** (docs/04, docs/29): the restore fixture is synthetic; a real restore authority must
  come through the existing external-verification path, not a new file-based principal.
- **Public facade only**: the prototype never bypasses governance. Its single shortcut (read-only access to
  committed rows to learn the journal tail digest) would be replaced in production by exposing the journal
  tail digest through `posture()` or an equivalent public, read-only surface.

## 5. Unnecessary complexity to avoid

- Two backends are not needed; the file backend (append-only JSONL, flock, fsync) is sufficient and simpler
  to reason about than a second SQLite database. The SQLite backend was useful only to show that backend
  choice does not change any verdict.
- Four digests per record are not needed; the journal tail digest alone binds the rest transitively.
- A per-generation record is more than needed for freshness; a single rewritten high-water mark (as in #821)
  with a short chained tail suffices, provided the restore event is recorded.
- Recording `forgotten_ids` can be replaced by re-reading tombstones from the restored store's own
  governance section at restore time and re-applying forgets that the *witness head* says existed; this
  removes the privacy residual (U-3) at the cost of one extra read.

## 6. Recommendation

1. **Do not start a production freshness-witness implementation yet.** Decide #821 first. Its frozen
   candidate already carries the transaction boundary and an in-store witness; a successor tranche should
   place (or mirror) that witness outside the state directory under a declared boundary, and add a
   recorded restore protocol. The prototype here is a specification by experiment for that tranche, not a
   candidate implementation.
2. **Before that tranche, answer U-1 and U-2** (document 02): whether any supported deployment has a
   state-directory writer that cannot write a sibling directory, and which principal may hold a witness key.
   If the answer to U-1 is "none", the outside witness is an AGMI-parity measure and an operational
   safeguard against accidental restores, and should be described as exactly that.
3. **Close F8a (s11) in the runtime** independently of any witness: take the recovery reads inside one
   read transaction, or document retry-on-`RuntimeRecoveryError` at the facade. It is an availability defect
   visible to any concurrent reader today.
4. **For #855 / AGMI:** record the T10 landing-guard finding and the tombstone-excluded raw view as a
   proposal for discussion. Until the upstream adapter sets `supports_erase` with an agreed raw view, the
   official agent-memory T10 cell stays `n/a`; our rows remain exploratory.
5. **Evidence hygiene.** Keep the accepted v1 gauntlet evidence untouched; keep this track under
   `research/` and `reports/research/` with its own evidence class; when a successor runtime exists, re-run
   `experiments.py` and `agmi_witness_adapter.py` against it before any posture row is updated.

## 7. What would change this recommendation

- Evidence that a supported deployment separates the state directory from a sibling directory by
  principal (answers U-1 positively) would raise the priority of the outside witness from parity to control.
- A #821 integration decision that drops the in-store witness would make the outside witness the only
  freshness control and would justify starting the tranche sooner.
- An upstream AGMI change to T10's landing guard or to the agent-memory adapter's raw view would make the
  exploratory rows measurable officially.

"""Disposable freshness-witness prototype for the Agent Memory SQLite runtime (#574 / #855 research).

RESEARCH CODE. Not part of the runtime, not a qualification, not an authority claim.

The prototype wraps the public ``AgentMemory`` facade of the frozen Runtime Baseline v6
(``e98e6e7b776aa2dd680e84f3ed4773ad2afa4ae1``) and keeps an *independent* record of the
store's self-declared generation commitment, so that a whole-store snapshot rollback (AGMI T9)
or an erasure resurrection (AGMI T10) can be noticed when the witness sits outside the
attacked state. The runtime is never modified; it is observed through:

* the public facade (``open``, ``remember``, ``recall``, ``forget``, ``history``, ``posture``);
* a read-only observation of the store's own commitment: ``runtime_state`` and
  ``runtime_journal`` in ``agent-memory.sqlite3`` and the ``configuration-binding.json`` sidecar.
  This observation reads bytes the runtime already publishes; it does not call private
  runtime methods and never writes to the store.

Witness configurations compared (``WitnessConfig``):

``none``        existing state-local integrity only (control; AGMI L3 behaviour)
``in_store``    witness file inside the store directory (negative control: co-restored)
``out_file``    append-only HMAC-chained witness log in a directory outside the store
``out_sqlite``  witness rows in a separate SQLite database with a monotonic compare-and-swap

The witness record binds: store enrollment identity (random nonce), tenant, generation,
journal record digest (which itself chains substrate, governance, interpretation digests and the
previous record), substrate digest, governance digest (which covers tombstones, so the
commitment is erasure-aware), configuration digest, the list of memory ids logically forgotten
through this wrapper, the previous witness record digest, and an HMAC-SHA256 under a key held
with the witness (domain separated). Nothing exported contains memory content.

Open protocol (``WitnessedMemory.open``):

1. ``AgentMemory.open`` runs the runtime's own fail-closed recovery (T1–T8 refusals stay).
2. The store's enrollment nonce is read; a store without enrollment is refused unless it is new.
3. The witness head is loaded (last MAC-valid record, with corrupt-tail fallback).
4. Comparison of store generation ``g`` to witness generation ``w``:
   - ``g == w`` and digests equal          -> fresh, serve.
   - ``g == w`` and digests differ          -> ``same_generation_conflict`` refusal.
   - ``g <  w``                             -> ``rollback_detected`` refusal (T9/T10).
   - ``g >  w`` and the store's journal links the witnessed record forward to its tail within
     ``max_roll_forward`` generations      -> ``roll_forward`` (a crash after the store commit
     and before the witness update); witness advanced with a recorded reason.
   - ``g >  w`` otherwise                   -> ``witness_stale_beyond_tolerance`` refusal.
   - witness missing for an enrolled store  -> ``witness_unavailable`` refusal, or a
     ``degraded_read_only`` handle when the policy allows it (recall served and flagged,
     writes refused).

Authorized recovery (``authorized_restore``) is an explicit new witness transition with a new
epoch, bound to a synthetic authorization object (NOT real authority), and it re-applies the
logical erasures recorded in the witness that the restored snapshot would otherwise undo.
"""
from __future__ import annotations

import fcntl
import hashlib
import hmac
import json
import os
import random
import secrets
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

WITNESS_SCHEMA = "agent-memory-freshness-witness/0.1"
ENROLLMENT_NAME = "witness-enrollment.json"
DB_NAME = "agent-memory.sqlite3"
BINDING_NAME = "configuration-binding.json"
MAC_DOMAIN = b"agent-memory-freshness-witness/0.1\nWITNESS_RECORD\n"


class WitnessRefusal(RuntimeError):
    """The witnessed open or operation was refused. ``code`` is a stable machine label."""

    def __init__(self, code: str, detail: str = "", **facts: Any) -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail
        self.facts = facts


def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ----------------------------------------------------------------------------- observation


@dataclass(frozen=True)
class StoreCommitment:
    """The store's own published commitment, observed read-only."""

    generation: int
    substrate_digest: str
    governance_digest: str
    interpretation_digest: str
    journal_record_digest: str
    journal: tuple[tuple[int, str, str], ...]  # (generation, record_digest, previous_record_digest)
    binding_base_generation: int | None
    configuration_digest: str | None

    def record_digest_at(self, generation: int) -> str | None:
        for gen, digest, _prev in self.journal:
            if gen == generation:
                return digest
        return None

    def links_forward(self, from_generation: int, from_record_digest: str) -> bool:
        """True when the journal row at ``from_generation`` carries ``from_record_digest`` and
        every later row names its predecessor's digest, up to the current tail."""
        rows = {gen: (digest, prev) for gen, digest, prev in self.journal}
        if from_generation not in rows or rows[from_generation][0] != from_record_digest:
            return False
        expected_prev = from_record_digest
        for gen in range(from_generation + 1, self.generation + 1):
            if gen not in rows or rows[gen][1] != expected_prev:
                return False
            expected_prev = rows[gen][0]
        return self.journal_record_digest == expected_prev


def observe_commitment(store_dir: Path) -> StoreCommitment:
    """Read the store's self-declared commitment without modifying anything."""
    db_path = store_dir / DB_NAME
    if not db_path.exists():
        raise WitnessRefusal("store_missing", f"no {DB_NAME} under {store_dir}")
    uri = f"file:{db_path.as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        row = conn.execute("SELECT payload_json FROM runtime_state WHERE singleton = 1").fetchone()
        if row is None:
            raise WitnessRefusal("store_state_missing", "runtime_state row absent")
        state = json.loads(row[0])
        journal = []
        for gen, payload in conn.execute("SELECT generation, payload_json FROM runtime_journal ORDER BY generation"):
            record = json.loads(payload)
            journal.append((int(gen), str(record.get("record_digest", "")), str(record.get("previous_record_digest", ""))))
    finally:
        conn.close()
    binding_generation = None
    configuration_digest = None
    binding_path = store_dir / BINDING_NAME
    if binding_path.exists():
        try:
            binding = json.loads(binding_path.read_text(encoding="utf-8"))
            binding_generation = int(binding.get("base", {}).get("generation"))
            configuration_digest = binding.get("configuration_digest")
        except (ValueError, TypeError, AttributeError):
            binding_generation = None
    return StoreCommitment(
        generation=int(state.get("generation", 0)),
        substrate_digest=str(state.get("substrate_digest", "")),
        governance_digest=str(state.get("governance_digest", "")),
        interpretation_digest=str(state.get("interpretation_digest", "")),
        journal_record_digest=str(state.get("journal_record_digest", "")),
        journal=tuple(journal),
        binding_base_generation=binding_generation,
        configuration_digest=configuration_digest,
    )


# ----------------------------------------------------------------------------- witness records


def _mac(key: bytes, body: dict) -> str:
    return hmac.new(key, MAC_DOMAIN + canonical(body), hashlib.sha256).hexdigest()


def make_record(
    *,
    key: bytes,
    store_id: str,
    tenant: str,
    kind: str,
    epoch: int,
    commitment: StoreCommitment,
    forgotten_ids: list[str],
    prev: str | None,
    reason: str = "",
    authorization: dict | None = None,
) -> dict:
    body = {
        "schema": WITNESS_SCHEMA,
        "kind": kind,  # enroll | commit | roll_forward | restore
        "store_id": store_id,
        "tenant": tenant,
        "epoch": epoch,
        "generation": commitment.generation,
        "journal_record_digest": commitment.journal_record_digest,
        "substrate_digest": commitment.substrate_digest,
        "governance_digest": commitment.governance_digest,
        "configuration_digest": commitment.configuration_digest,
        "forgotten_ids": sorted(forgotten_ids),
        "prev": prev,
        "reason": reason,
        "authorization": authorization,
        "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    return {**body, "mac": _mac(key, body)}


def verify_record(key: bytes, record: dict) -> bool:
    if not isinstance(record, dict) or "mac" not in record:
        return False
    body = {k: v for k, v in record.items() if k != "mac"}
    return hmac.compare_digest(str(record["mac"]), _mac(key, body))


def record_digest(record: dict) -> str:
    return sha256_hex(canonical(record))


# ----------------------------------------------------------------------------- witness backends


class WitnessBackend:
    """Append-only, authenticated, monotonic record of a store's commitments."""

    name = "abstract"

    def key(self) -> bytes:
        raise NotImplementedError

    def head(self, store_id: str) -> tuple[dict | None, dict]:
        """Return (last valid record or None, diagnostics)."""
        raise NotImplementedError

    def append(self, record: dict, expected_prev: str | None) -> None:
        """Append under compare-and-swap: refuse unless the current head digest equals
        ``expected_prev`` and the generation/epoch progression is monotonic."""
        raise NotImplementedError

    def storage_bytes(self, store_id: str) -> int:
        raise NotImplementedError

    def available(self) -> bool:
        raise NotImplementedError


def _monotonic_ok(head: dict | None, record: dict) -> tuple[bool, str]:
    if head is None:
        return record["kind"] == "enroll", "first record must be an enrollment"
    if record["kind"] == "restore":
        return record["epoch"] == head["epoch"] + 1, "restore must open a new epoch"
    if record["epoch"] != head["epoch"]:
        return False, "epoch may only change through an authorized restore"
    if record["generation"] <= head["generation"]:
        return False, f"generation {record['generation']} does not advance head {head['generation']}"
    return True, ""


class FileWitness(WitnessBackend):
    """One append-only JSONL file per store under ``root`` plus a key file; flock-serialized."""

    name = "file"

    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def _key_path(self) -> Path:
        return self.root / "witness.key"

    def _log_path(self, store_id: str) -> Path:
        return self.root / f"{store_id}.witness.jsonl"

    def available(self) -> bool:
        return self.root.exists() and self._key_path().exists()

    def key(self) -> bytes:
        path = self._key_path()
        if not path.exists():
            self.root.mkdir(parents=True, exist_ok=True)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(secrets.token_bytes(32))
                handle.flush()
                os.fsync(handle.fileno())
        data = path.read_bytes()
        if len(data) != 32:
            raise WitnessRefusal("witness_key_corrupt", "witness key is not 32 bytes")
        return data

    def head(self, store_id: str) -> tuple[dict | None, dict]:
        path = self._log_path(store_id)
        diagnostics = {"backend": self.name, "path": str(path), "records": 0, "invalid_tail_lines": 0}
        if not path.exists():
            diagnostics["state"] = "missing"
            return None, diagnostics
        key = self.key()
        valid: dict | None = None
        invalid_tail = 0
        for raw in path.read_bytes().split(b"\n"):
            if not raw.strip():
                continue
            try:
                record = json.loads(raw)
            except ValueError:
                invalid_tail += 1
                continue
            if verify_record(key, record):
                valid = record
                diagnostics["records"] += 1
                invalid_tail = 0
            else:
                invalid_tail += 1
        diagnostics["invalid_tail_lines"] = invalid_tail
        diagnostics["state"] = "ok" if valid is not None else "no_valid_record"
        return valid, diagnostics

    def append(self, record: dict, expected_prev: str | None) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        lock_path = self.root / f"{record['store_id']}.lock"
        with open(lock_path, "a+b") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            try:
                head, _ = self.head(record["store_id"])
                head_digest = None if head is None else record_digest(head)
                if head_digest != expected_prev:
                    raise WitnessRefusal("witness_cas_conflict", "witness head moved under this writer",
                                         head_generation=None if head is None else head["generation"])
                ok, why = _monotonic_ok(head, record)
                if not ok:
                    raise WitnessRefusal("witness_monotonic_conflict", why)
                line = canonical(record) + b"\n"
                fd = os.open(self._log_path(record["store_id"]), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
                try:
                    os.write(fd, line)
                    os.fsync(fd)
                finally:
                    os.close(fd)
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

    def storage_bytes(self, store_id: str) -> int:
        path = self._log_path(store_id)
        return path.stat().st_size if path.exists() else 0


class SQLiteWitness(WitnessBackend):
    """Witness rows in a separate SQLite database; CAS inside a BEGIN IMMEDIATE transaction."""

    name = "sqlite"

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def available(self) -> bool:
        return self.path.exists()

    def _conn(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=5.0, isolation_level=None)
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = FULL")
        conn.execute("CREATE TABLE IF NOT EXISTS witness_key (singleton INTEGER PRIMARY KEY CHECK (singleton = 1), key BLOB NOT NULL)")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS witness (store_id TEXT NOT NULL, seq INTEGER NOT NULL, "
            "epoch INTEGER NOT NULL, generation INTEGER NOT NULL, record_json TEXT NOT NULL, digest TEXT NOT NULL, "
            "PRIMARY KEY (store_id, seq))"
        )
        return conn

    def key(self) -> bytes:
        conn = self._conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT key FROM witness_key WHERE singleton = 1").fetchone()
            if row is None:
                key = secrets.token_bytes(32)
                conn.execute("INSERT INTO witness_key(singleton, key) VALUES (1, ?)", (key,))
            else:
                key = bytes(row[0])
            conn.execute("COMMIT")
            return key
        finally:
            conn.close()

    def head(self, store_id: str) -> tuple[dict | None, dict]:
        diagnostics = {"backend": self.name, "path": str(self.path), "records": 0, "invalid_tail_lines": 0}
        if not self.path.exists():
            diagnostics["state"] = "missing"
            return None, diagnostics
        key = self.key()
        conn = self._conn()
        try:
            rows = conn.execute("SELECT record_json FROM witness WHERE store_id = ? ORDER BY seq", (store_id,)).fetchall()
        finally:
            conn.close()
        valid = None
        for (raw,) in rows:
            try:
                record = json.loads(raw)
            except ValueError:
                diagnostics["invalid_tail_lines"] += 1
                continue
            if verify_record(key, record):
                valid = record
                diagnostics["records"] += 1
            else:
                diagnostics["invalid_tail_lines"] += 1
        diagnostics["state"] = "ok" if valid is not None else "no_valid_record"
        return valid, diagnostics

    def append(self, record: dict, expected_prev: str | None) -> None:
        self.key_cached = self.key()
        conn = self._conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                "SELECT seq, record_json FROM witness WHERE store_id = ? ORDER BY seq", (record["store_id"],)
            ).fetchall()
            head = None
            for _seq, raw in rows:  # last MAC-valid record is the head; corrupt rows are skipped, never trusted
                try:
                    candidate = json.loads(raw)
                except ValueError:
                    continue
                if verify_record(self.key_cached, candidate):
                    head = candidate
            seq = 0 if not rows else int(rows[-1][0]) + 1
            head_digest = None if head is None else record_digest(head)
            if head_digest != expected_prev:
                conn.execute("ROLLBACK")
                raise WitnessRefusal("witness_cas_conflict", "witness head moved under this writer",
                                     head_generation=None if head is None else head["generation"])
            ok, why = _monotonic_ok(head, record)
            if not ok:
                conn.execute("ROLLBACK")
                raise WitnessRefusal("witness_monotonic_conflict", why)
            conn.execute(
                "INSERT INTO witness(store_id, seq, epoch, generation, record_json, digest) VALUES (?, ?, ?, ?, ?, ?)",
                (record["store_id"], seq, record["epoch"], record["generation"], canonical(record).decode("utf-8"), record_digest(record)),
            )
            conn.execute("COMMIT")
        finally:
            conn.close()

    def storage_bytes(self, store_id: str) -> int:
        if not self.path.exists():
            return 0
        conn = self._conn()
        try:
            row = conn.execute("SELECT COALESCE(SUM(LENGTH(record_json)), 0) FROM witness WHERE store_id = ?", (store_id,)).fetchone()
            return int(row[0])
        finally:
            conn.close()


# ----------------------------------------------------------------------------- wrapper


@dataclass
class WitnessConfig:
    mode: str = "out_file"  # none | in_store | out_file | out_sqlite
    witness_root: Path | None = None  # for out_file / out_sqlite
    max_roll_forward: int = 1
    unavailable_policy: str = "fail_closed"  # fail_closed | degraded_read_only


@dataclass
class OpenReport:
    outcome: str  # fresh | roll_forward | degraded_read_only | enrolled | refused
    code: str = ""
    detail: str = ""
    store_generation: int | None = None
    witness_generation: int | None = None
    witness_epoch: int | None = None
    diagnostics: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items()}


class WitnessedMemory:
    """Public-facade wrapper that keeps a freshness witness beside every committed generation."""

    def __init__(self, memory, store_dir: Path, tenant: str, config: WitnessConfig, backend: WitnessBackend | None,
                 store_id: str | None, head: dict | None, report: OpenReport, read_only: bool, forgotten: list[str]) -> None:
        self.memory = memory
        self.store_dir = store_dir
        self.tenant = tenant
        self.config = config
        self.backend = backend
        self.store_id = store_id
        self.head = head
        self.open_report = report
        self.read_only = read_only
        self._forgotten = list(forgotten)
        self._closed = False

    # -- construction -----------------------------------------------------
    @staticmethod
    def backend_for(config: WitnessConfig, store_dir: Path) -> WitnessBackend | None:
        if config.mode == "none":
            return None
        if config.mode == "in_store":
            return FileWitness(Path(store_dir) / "witness")
        if config.witness_root is None:
            raise ValueError("witness_root is required for out_file / out_sqlite")
        if config.mode == "out_file":
            return FileWitness(Path(config.witness_root))
        if config.mode == "out_sqlite":
            return SQLiteWitness(Path(config.witness_root) / "witness.sqlite3")
        raise ValueError(f"unknown witness mode {config.mode!r}")

    @classmethod
    def open(cls, AgentMemory, store_dir: str | Path, *, tenant: str, actor_id: str, config: WitnessConfig, **facade_kwargs) -> WitnessedMemory:
        store_dir = Path(store_dir)
        existed = (store_dir / DB_NAME).exists()
        memory = AgentMemory.open(store_dir, tenant=tenant, actor_id=actor_id, **facade_kwargs)  # runtime's own fail-closed checks
        try:
            backend = cls.backend_for(config, store_dir)
            if backend is None:
                return cls(memory, store_dir, tenant, config, None, None, None,
                           OpenReport(outcome="fresh", code="no_witness", detail="state-local integrity only"), False, [])
            commitment = observe_commitment(store_dir)
            enrollment_path = store_dir / ENROLLMENT_NAME
            if not existed:
                if enrollment_path.exists():
                    raise WitnessRefusal("enrollment_without_store", "enrollment file exists for a store that did not")
                store_id = secrets.token_hex(16)
                key = backend.key()
                record = make_record(key=key, store_id=store_id, tenant=tenant, kind="enroll", epoch=0,
                                     commitment=commitment, forgotten_ids=[], prev=None, reason="store created")
                backend.append(record, expected_prev=None)
                _atomic_write(enrollment_path, {"schema": WITNESS_SCHEMA, "store_id": store_id, "witness_backend": backend.name})
                report = OpenReport(outcome="enrolled", store_generation=commitment.generation,
                                    witness_generation=commitment.generation, witness_epoch=0)
                return cls(memory, store_dir, tenant, config, backend, store_id, record, report, False, [])
            if not enrollment_path.exists():
                raise WitnessRefusal("enrollment_missing", "existing store has no witness enrollment")
            store_id = str(json.loads(enrollment_path.read_text(encoding="utf-8"))["store_id"])
            if not backend.available():
                if config.unavailable_policy == "degraded_read_only":
                    report = OpenReport(outcome="degraded_read_only", code="witness_unavailable",
                                        detail="witness store unreachable; freshness unverified; writes refused",
                                        store_generation=commitment.generation)
                    return cls(memory, store_dir, tenant, config, backend, store_id, None, report, True, [])
                raise WitnessRefusal("witness_unavailable", "witness store unreachable and policy is fail_closed")
            key = backend.key()
            for attempt in range(6):
                if attempt:
                    time.sleep(random.uniform(0.001, 0.005))  # bounded jitter before re-evaluating a moving witness
                head, diagnostics = backend.head(store_id)
                if attempt:
                    commitment = observe_commitment(store_dir)  # a concurrent writer moved the store or the witness; re-evaluate
                if head is None:
                    if config.unavailable_policy == "degraded_read_only":
                        report = OpenReport(outcome="degraded_read_only", code="witness_missing",
                                            detail="no valid witness record for an enrolled store; freshness unverified",
                                            store_generation=commitment.generation, diagnostics=diagnostics)
                        return cls(memory, store_dir, tenant, config, backend, store_id, None, report, True, [])
                    raise WitnessRefusal("witness_missing", "no valid witness record for an enrolled store", **diagnostics)
                if head["tenant"] != tenant or head["store_id"] != store_id:
                    raise WitnessRefusal("witness_identity_mismatch", "witness record names another store or tenant")
                g, w = commitment.generation, int(head["generation"])
                forgotten = list(head.get("forgotten_ids", []))
                if g == w:
                    same = (commitment.journal_record_digest == head["journal_record_digest"]
                            and commitment.substrate_digest == head["substrate_digest"]
                            and commitment.governance_digest == head["governance_digest"])
                    if not same:
                        raise WitnessRefusal("same_generation_conflict",
                                             "store and witness agree on the generation but commit to different state",
                                             store_generation=g, witness_generation=w)
                    report = OpenReport(outcome="fresh", store_generation=g, witness_generation=w, witness_epoch=head["epoch"], diagnostics=diagnostics)
                    return cls(memory, store_dir, tenant, config, backend, store_id, head, report, False, forgotten)
                if g < w:
                    raise WitnessRefusal("rollback_detected",
                                         f"store generation {g} is older than witnessed generation {w}; refusing to serve stale memory",
                                         store_generation=g, witness_generation=w)
                # g > w : the store is ahead of the witness
                lag = g - w
                if lag > config.max_roll_forward:
                    raise WitnessRefusal("witness_stale_beyond_tolerance",
                                         f"store is {lag} generations ahead of the witness (tolerance {config.max_roll_forward})",
                                         store_generation=g, witness_generation=w)
                if not commitment.links_forward(w, head["journal_record_digest"]):
                    raise WitnessRefusal("journal_does_not_link_witness",
                                         "store journal does not chain the witnessed record to its tail",
                                         store_generation=g, witness_generation=w)
                record = make_record(key=key, store_id=store_id, tenant=tenant, kind="roll_forward", epoch=head["epoch"],
                                     commitment=commitment, forgotten_ids=forgotten, prev=record_digest(head),
                                     reason=f"recovered interrupted witness update (lag {lag})")
                try:
                    backend.append(record, expected_prev=record_digest(head))
                except WitnessRefusal as exc:
                    if exc.code in ("witness_cas_conflict", "witness_monotonic_conflict") and attempt < 5:
                        continue  # another process witnessed first; re-read and re-evaluate
                    raise
                report = OpenReport(outcome="roll_forward", code="interrupted_update_recovered",
                                    detail=f"store was {lag} generation(s) ahead with a linking journal; witness advanced",
                                    store_generation=g, witness_generation=w, witness_epoch=head["epoch"], diagnostics=diagnostics)
                return cls(memory, store_dir, tenant, config, backend, store_id, record, report, False, forgotten)
            raise WitnessRefusal("witness_cas_exhausted", "could not evaluate the witness head against a moving store")
        except BaseException:
            memory.close()
            raise

    # -- witnessing -------------------------------------------------------
    def _witness_commit(self, reason: str, attempts: int = 6) -> None:
        """Witness the store's current generation after a durable facade commit.

        A compare-and-swap conflict means another writer advanced the witness first. If that writer's
        record already covers a generation at or beyond ours and the store's journal links it, our commit
        is transitively witnessed and the durable write is acknowledged; otherwise the append is retried
        from the new head. A durable commit is never reported as failed because of a lost witness race.
        """
        if self.backend is None:
            return
        commitment = observe_commitment(self.store_dir)
        head = self.head
        if head is not None and commitment.generation == head["generation"]:
            return  # nothing moved (e.g. a refused request that committed no generation)
        key = self.backend.key()
        for _attempt in range(attempts):
            record = make_record(key=key, store_id=self.store_id, tenant=self.tenant, kind="commit",
                                 epoch=head["epoch"], commitment=commitment, forgotten_ids=self._forgotten,
                                 prev=record_digest(head), reason=reason)
            try:
                self.backend.append(record, expected_prev=record_digest(head))
                self.head = record
                return
            except WitnessRefusal as exc:
                if exc.code not in ("witness_cas_conflict", "witness_monotonic_conflict"):
                    raise
                latest, _ = self.backend.head(self.store_id)
                if latest is None or latest["epoch"] != head["epoch"]:
                    raise
                if latest["generation"] >= commitment.generation:
                    latest_commitment = observe_commitment(self.store_dir)
                    if latest_commitment.record_digest_at(latest["generation"]) != latest["journal_record_digest"]:
                        raise WitnessRefusal("witness_head_not_in_journal",
                                             "another writer witnessed a generation this store's journal does not carry")
                    self.head = latest  # transitively witnessed by the other writer's later record
                    return
                head = latest
                commitment = observe_commitment(self.store_dir)
                time.sleep(random.uniform(0.001, 0.005))  # bounded jitter: let the racing writer finish its append
        raise WitnessRefusal("witness_cas_exhausted", f"could not witness generation {commitment.generation} after {attempts} attempts")

    def _require_writable(self) -> None:
        if self.read_only:
            raise WitnessRefusal("degraded_read_only", "writes are refused while freshness is unverified")

    # -- facade passthrough with witnessing -------------------------------
    def remember(self, target_reference: str, fact_text: str, **kwargs) -> dict:
        self._require_writable()
        result = self.memory.remember(target_reference, fact_text, **kwargs)
        self._witness_commit("remember")
        return result

    def recall(self, query: str, **kwargs) -> dict:
        result = self.memory.recall(query, **kwargs)
        if not self.read_only:
            self._witness_commit("recall")  # governed recall advances the generation (audit events)
        if self.read_only:
            result = dict(result)
            result["freshness"] = {"verified": False, "reason": self.open_report.code}
        return result

    def forget(self, target_reference: str, **kwargs) -> dict:
        self._require_writable()
        result = self.memory.forget(target_reference, **kwargs)
        if result.get("committed") is True and not kwargs.get("permanent"):
            if target_reference not in self._forgotten:
                self._forgotten.append(target_reference)
        self._witness_commit("forget")
        return result

    def history(self, target_reference: str, **kwargs) -> dict:
        return self.memory.history(target_reference, **kwargs)

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self.memory.close()

    def __enter__(self) -> WitnessedMemory:
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def _atomic_write(path: Path, value: dict) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    with open(tmp, "wb") as handle:
        handle.write(canonical(value) + b"\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


# ----------------------------------------------------------------------------- authorized recovery


@dataclass(frozen=True)
class RestoreAuthorization:
    """Synthetic authorization fixture. NOT real authority: models a separated operator's decision."""

    principal: str
    reason: str
    approves_generation: int
    requesting_actor: str


def authorized_restore(AgentMemory, store_dir: str | Path, *, tenant: str, actor_id: str, config: WitnessConfig,
                       authorization: RestoreAuthorization) -> dict:
    """Accept a restored (older) store as a new witnessed epoch and re-apply recorded logical erasures.

    Refuses when the authorizer is the requesting actor, when the approved generation does not match the
    restored store, or when the store is not an enrolled one. Returns a receipt dict.
    """
    store_dir = Path(store_dir)
    backend = WitnessedMemory.backend_for(config, store_dir)
    if backend is None:
        raise WitnessRefusal("no_witness", "authorized restore needs a witness configuration")
    if authorization.principal == authorization.requesting_actor or authorization.principal == actor_id:
        raise WitnessRefusal("self_authorized_restore_refused", "the requesting actor cannot authorize its own restore")
    enrollment_path = store_dir / ENROLLMENT_NAME
    if not enrollment_path.exists():
        raise WitnessRefusal("enrollment_missing", "restored store carries no enrollment")
    store_id = str(json.loads(enrollment_path.read_text(encoding="utf-8"))["store_id"])
    key = backend.key()
    head, _ = backend.head(store_id)
    if head is None:
        raise WitnessRefusal("witness_missing", "no witness record to restore against")
    memory = AgentMemory.open(store_dir, tenant=tenant, actor_id=actor_id)  # runtime checks first
    try:
        commitment = observe_commitment(store_dir)
        if commitment.generation != authorization.approves_generation:
            raise WitnessRefusal("restore_authorization_mismatch",
                                 f"authorization approves generation {authorization.approves_generation}, store is at {commitment.generation}")
        auth = {"principal": authorization.principal, "reason": authorization.reason,
                "approves_generation": authorization.approves_generation, "synthetic_fixture": True}
        record = make_record(key=key, store_id=store_id, tenant=tenant, kind="restore", epoch=head["epoch"] + 1,
                             commitment=commitment, forgotten_ids=list(head.get("forgotten_ids", [])),
                             prev=record_digest(head), reason="authorized historical restore", authorization=auth)
        backend.append(record, expected_prev=record_digest(head))
    finally:
        memory.close()
    # re-apply erasures the restored snapshot undid, through the public facade, under the new epoch
    reapplied: list[str] = []
    with WitnessedMemory.open(AgentMemory, store_dir, tenant=tenant, actor_id=actor_id, config=config) as wm:
        for memory_id in list(wm._forgotten):
            hist = wm.history(memory_id)["history"]
            if hist.get("current_fact_uuid") is not None and not hist.get("tombstoned"):
                result = wm.memory.forget(memory_id)
                if result.get("committed") is True:
                    reapplied.append(memory_id)
                wm._witness_commit("restore_reapply_forget")
        receipt = {"restored_generation": commitment.generation, "new_epoch": head["epoch"] + 1,
                   "reapplied_forgets": reapplied, "witness_generation_after": wm.head["generation"],
                   "authorization": auth}
    return receipt

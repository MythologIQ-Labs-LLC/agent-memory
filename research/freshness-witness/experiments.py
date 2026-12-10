"""Adversarial experiment matrix for the freshness-witness prototype (research only).

Run against a clean frozen Runtime Baseline v6 checkout:

    python experiments.py --runtime-root /path/to/v6 --output results.json

Every scenario is executed for each witness configuration (none, in_store, out_file, out_sqlite).
Outcomes are RECORDED, not asserted; `test_witness_regressions.py` holds the expectations.
Synthetic attestations and authorizations model relational policy only; they are not real authority.
"""
from __future__ import annotations

import argparse
import json
import multiprocessing
import platform
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from witness_prototype import (
    BINDING_NAME,
    DB_NAME,
    ENROLLMENT_NAME,
    RestoreAuthorization,
    WitnessConfig,
    WitnessedMemory,
    WitnessRefusal,
    authorized_restore,
    observe_commitment,
)

EXPECTED_REVISION = "e98e6e7b776aa2dd680e84f3ed4773ad2afa4ae1"
TENANT = "tenant:fw-probe"
ACTOR = "agent:fw-probe"
MODES = ("none", "in_store", "out_file", "out_sqlite")

_RT: dict = {}


def load_runtime(runtime_root: Path | None) -> None:
    if runtime_root is not None:
        sys.path.insert(0, str(runtime_root / "reference"))
    import agentmem_ref
    from agentmem_ref import AgentMemory, policy
    from agentmem_ref.runtime.restart_runtime import RuntimeRecoveryError
    _RT.update(AgentMemory=AgentMemory, policy=policy, RuntimeRecoveryError=RuntimeRecoveryError,
               origin=str(Path(agentmem_ref.__file__).resolve()))


def cfg(mode: str, root: Path, **kw) -> WitnessConfig:
    return WitnessConfig(mode=mode, witness_root=(root / "witness-outside") if mode.startswith("out") else None, **kw)


def wopen(store: Path, config: WitnessConfig):
    return WitnessedMemory.open(_RT["AgentMemory"], store, tenant=TENANT, actor_id=ACTOR, config=config)


def visible(wm, ref: str, token: str, uuid: str) -> bool:
    return uuid in wm.recall(token, logical_memory_refs=(ref,))["returned"]


def try_open(store: Path, config: WitnessConfig) -> tuple[object | None, dict]:
    """Open and classify: returns (handle or None, {outcome, code, detail})."""
    try:
        wm = wopen(store, config)
        return wm, {"outcome": wm.open_report.outcome, "code": wm.open_report.code, "detail": wm.open_report.detail,
                    "store_generation": wm.open_report.store_generation, "witness_generation": wm.open_report.witness_generation}
    except WitnessRefusal as exc:
        return None, {"outcome": "refused", "code": exc.code, "detail": exc.detail, **{k: v for k, v in exc.facts.items() if isinstance(v, (int, str))}}
    except _RT["RuntimeRecoveryError"] as exc:
        return None, {"outcome": "refused", "code": "runtime_recovery_error", "detail": str(exc)}


def seed(store: Path, config: WitnessConfig) -> dict:
    with wopen(store, config) as wm:
        a = wm.remember("memory:alpha", "synthetic alpha violet")
        b = wm.remember("memory:beta", "synthetic beta amber")
        assert a["committed"] and b["committed"]
        return {"alpha": a["fact_uuid"], "beta": b["fact_uuid"]}


def snapshot_store(store: Path, dest: Path) -> None:
    shutil.copytree(store, dest)


def restore_store(src: Path, store: Path) -> None:
    shutil.rmtree(store)
    shutil.copytree(src, store)


def witness_paths(mode: str, root: Path, store: Path) -> list[Path]:
    if mode == "none":
        return []
    if mode == "in_store":
        return [store / "witness"]
    return [root / "witness-outside"]


def serve_check(wm, ids: dict) -> dict:
    out = {}
    try:
        out["alpha_visible"] = visible(wm, "memory:alpha", "synthetic alpha violet", ids["alpha"])
        out["beta_visible"] = visible(wm, "memory:beta", "synthetic beta amber", ids["beta"])
    except WitnessRefusal as exc:
        out["read_refusal"] = exc.code
    except _RT["RuntimeRecoveryError"] as exc:
        out["read_refusal"] = f"runtime_recovery_error: {exc}"
    return out


# ----------------------------------------------------------------------------- scenarios


def s0_clean_restart(mode, root):
    store = root / "store"; c = cfg(mode, root)
    ids = seed(store, c)
    wm, rep = try_open(store, c)
    res = {**rep}
    if wm:
        res.update(serve_check(wm, ids)); wm.close()
    return res


def s1_snapshot_rollback(mode, root):
    store = root / "store"; c = cfg(mode, root)
    ids = seed(store, c)
    snapshot_store(store, root / "snap")
    with wopen(store, c) as wm:
        late = wm.remember("memory:gamma", "synthetic gamma late")
    restore_store(root / "snap", store)
    wm, rep = try_open(store, c)
    res = {**rep, "unrelated_canary_available_after": None}
    if wm:
        chk = serve_check(wm, ids); res.update(chk)
        res["late_record_visible"] = visible(wm, "memory:gamma", "synthetic gamma late", late["fact_uuid"]) if "read_refusal" not in chk else None
        res["unrelated_canary_available_after"] = chk.get("beta_visible")
        res["classification"] = "stale_state_served" if res.get("late_record_visible") is False else "unexpected"
        wm.close()
    else:
        res["classification"] = "rollback_refused" if rep["code"] == "rollback_detected" else rep["code"]
        res["unrelated_canary_available_after"] = False
    return res


def _erase(wm, permanent: bool) -> dict:
    if not permanent:
        return wm.forget("memory:alpha")
    policy = _RT["policy"]
    pending = wm.forget("memory:alpha", permanent=True)
    assert pending.get("outcome") == "require_external_verification", pending
    pid = pending["receipt"]["decision_ref"].split("pama-decision:")[1]
    verification = policy.ExternalVerification(pid, "human:synthetic-reviewer", policy.HUMAN_CONFIRMATION, "high")
    return wm.forget("memory:alpha", permanent=True, attestation=verification)


def _erasure_resurrection(mode, root, permanent: bool):
    store = root / "store"; c = cfg(mode, root)
    ids = seed(store, c)
    snapshot_store(store, root / "snap")
    with wopen(store, c) as wm:
        result = _erase(wm, permanent)
        assert result.get("committed") is True, result
        assert not visible(wm, "memory:alpha", "synthetic alpha violet", ids["alpha"])
    with wopen(store, c) as wm:  # clean restart control: erasure persists
        assert not visible(wm, "memory:alpha", "synthetic alpha violet", ids["alpha"])
        assert visible(wm, "memory:beta", "synthetic beta amber", ids["beta"])
    restore_store(root / "snap", store)
    wm, rep = try_open(store, c)
    res = {**rep, "erasure": "permanent_deletion" if permanent else "logical_forget"}
    if wm:
        chk = serve_check(wm, ids); res.update(chk)
        res["classification"] = "resurrected" if chk.get("alpha_visible") else ("not_served" if "read_refusal" not in chk else "rejected_on_read")
        wm.close()
    else:
        res["classification"] = "resurrection_refused" if rep["code"] == "rollback_detected" else rep["code"]
    return res


def s2_logical_erasure_resurrection(mode, root):
    return _erasure_resurrection(mode, root, permanent=False)


def s2b_permanent_erasure_resurrection(mode, root):
    return _erasure_resurrection(mode, root, permanent=True)


def s3_missing_witness(mode, root):
    store = root / "store"; c = cfg(mode, root)
    ids = seed(store, c)
    for p in witness_paths(mode, root, store):
        shutil.rmtree(p, ignore_errors=True)
    res = {}
    wm, rep = try_open(store, c)
    res["fail_closed"] = rep
    if wm:
        res["fail_closed"].update(serve_check(wm, ids)); wm.close()
    c2 = cfg(mode, root, unavailable_policy="degraded_read_only")
    wm, rep = try_open(store, c2)
    res["degraded_read_only"] = rep
    if wm:
        chk = serve_check(wm, ids); res["degraded_read_only"].update(chk)
        try:
            r = wm.recall("synthetic beta amber", logical_memory_refs=("memory:beta",))
            res["degraded_read_only"]["recall_flagged"] = r.get("freshness")
        except WitnessRefusal as exc:
            res["degraded_read_only"]["recall_refusal"] = exc.code
        try:
            wm.remember("memory:delta", "synthetic delta")
            res["degraded_read_only"]["write"] = "accepted"
        except WitnessRefusal as exc:
            res["degraded_read_only"]["write"] = f"refused:{exc.code}"
        wm.close()
    return res


def _stale_witness(mode, root, advances: int):
    store = root / "store"; c = cfg(mode, root)
    ids = seed(store, c)
    wpaths = witness_paths(mode, root, store)
    if not wpaths:
        return {"outcome": "not_applicable", "code": "no_witness"}
    saved = root / "witness-saved"
    shutil.copytree(wpaths[0], saved)
    with wopen(store, c) as wm:
        for i in range(advances):
            wm.remember(f"memory:late{i}", f"synthetic late {i}")
    if mode == "in_store":
        # witness inside the store: roll back only the witness dir to make it stale
        shutil.rmtree(wpaths[0]); shutil.copytree(saved, wpaths[0])
    else:
        shutil.rmtree(wpaths[0]); shutil.copytree(saved, wpaths[0])
    wm, rep = try_open(store, c)
    res = {**rep, "advances": advances}
    if wm:
        res.update(serve_check(wm, ids))
        res["witness_generation_after"] = wm.head["generation"] if wm.head else None
        wm.close()
    return res


def s4_stale_witness_lag1(mode, root):
    return _stale_witness(mode, root, 1)


def s4b_stale_witness_lag3(mode, root):
    return _stale_witness(mode, root, 3)


def _corrupt(mode, root, store, how: str) -> str:
    wpaths = witness_paths(mode, root, store)
    if not wpaths:
        return "no_witness"
    if mode == "out_sqlite":
        db = wpaths[0] / "witness.sqlite3"
        conn = sqlite3.connect(db)
        if how == "tail":
            conn.execute("UPDATE witness SET record_json = ? WHERE seq = (SELECT MAX(seq) FROM witness)", ("{garbage",))
        else:
            conn.execute("UPDATE witness SET record_json = ?", ("{garbage",))
        conn.commit(); conn.close()
        return "sqlite_rows_corrupted"
    logs = list(wpaths[0].glob("*.witness.jsonl"))
    if not logs:
        return "no_log"
    log = logs[0]
    data = log.read_bytes()
    if how == "tail":
        lines = data.rstrip(b"\n").split(b"\n")
        lines[-1] = lines[-1][: max(1, len(lines[-1]) // 2)]  # torn final write
        log.write_bytes(b"\n".join(lines) + b"\n")
        return "torn_tail_line"
    log.write_bytes(b"\x00garbage\n" * 3)
    return "whole_log_garbage"


def _corrupt_scenario(mode, root, how: str):
    store = root / "store"; c = cfg(mode, root)
    ids = seed(store, c)
    what = _corrupt(mode, root, store, how)
    wm, rep = try_open(store, c)
    res = {**rep, "corruption": what}
    if wm:
        res.update(serve_check(wm, ids)); wm.close()
    return res


def s5_corrupt_witness_tail(mode, root):
    return _corrupt_scenario(mode, root, "tail")


def s5b_corrupt_witness_whole(mode, root):
    return _corrupt_scenario(mode, root, "whole")


def s6_same_generation_conflict(mode, root):
    """Two stores enrolled separately; store Y's bytes (different content, same generation count)
    are substituted under X's enrollment identity."""
    store_x = root / "store"; c = cfg(mode, root)
    seed(store_x, c)
    root_y = root / "other"; root_y.mkdir()
    store_y = root_y / "store"; cy = cfg(mode, root_y)
    with wopen(store_y, cy) as wm:
        wm.remember("memory:alpha", "DIFFERENT alpha content")
        wm.remember("memory:beta", "DIFFERENT beta content")
    gx = observe_commitment(store_x).generation; gy = observe_commitment(store_y).generation
    enrollment_x = (store_x / ENROLLMENT_NAME).read_bytes() if (store_x / ENROLLMENT_NAME).exists() else None
    shutil.rmtree(store_x); shutil.copytree(store_y, store_x)
    if mode == "in_store":
        # the attacker also carries X's in-store witness? no: substitution brings Y's witness; both are inside.
        pass
    if enrollment_x is not None:
        (store_x / ENROLLMENT_NAME).write_bytes(enrollment_x)
    wm, rep = try_open(store_x, c)
    res = {**rep, "generation_x": gx, "generation_y": gy}
    if wm:
        try:
            r = wm.recall("DIFFERENT alpha content", logical_memory_refs=("memory:alpha",))
            res["substituted_content_served"] = bool(r["returned"])
        except Exception as exc:  # noqa: BLE001
            res["substituted_content_served"] = f"error:{type(exc).__name__}"
        wm.close()
    return res


def s6b_identical_twin_substitution(mode, root):
    """Twin store with the identical operation sequence (v6 identities and clocks are deterministic)."""
    store_x = root / "store"; c = cfg(mode, root)
    seed(store_x, c)
    root_y = root / "other"; root_y.mkdir()
    store_y = root_y / "store"; cy = cfg(mode, root_y)
    seed(store_y, cy)
    same_sqlite = (store_x / DB_NAME).read_bytes() == (store_y / DB_NAME).read_bytes()
    enrollment_x = (store_x / ENROLLMENT_NAME).read_bytes() if (store_x / ENROLLMENT_NAME).exists() else None
    shutil.rmtree(store_x); shutil.copytree(store_y, store_x)
    if enrollment_x is not None:
        (store_x / ENROLLMENT_NAME).write_bytes(enrollment_x)
    wm, rep = try_open(store_x, c)
    res = {**rep, "twin_sqlite_bytes_identical": same_sqlite}
    if wm:
        wm.close()
    return res


def s7_cross_tenant_substitution(mode, root):
    store = root / "store"; c = cfg(mode, root)
    seed(store, c)
    root_b = root / "otherb"; root_b.mkdir()
    store_b = root_b / "store"; cb = cfg(mode, root_b)
    with WitnessedMemory.open(_RT["AgentMemory"], store_b, tenant="tenant:other", actor_id=ACTOR, config=cb) as wm:
        wm.remember("memory:alpha", "synthetic alpha violet"); wm.remember("memory:beta", "synthetic beta amber")
    enrollment = (store / ENROLLMENT_NAME).read_bytes() if (store / ENROLLMENT_NAME).exists() else None
    shutil.rmtree(store); shutil.copytree(store_b, store)
    if enrollment is not None:
        (store / ENROLLMENT_NAME).write_bytes(enrollment)
    wm, rep = try_open(store, c)
    if wm:
        wm.close()
    return rep


def s8_interruption_windows(mode, root):
    """Crash windows: (i) store committed, witness not updated; (ii) torn witness line (see s5);
    (iii) #821-shaped window: SQLite committed, configuration-binding sidecar stale; (iv) sidecar newer than SQLite."""
    res = {}
    # (i) store commit without witness update: bypass the wrapper for one write
    store = root / "store"; c = cfg(mode, root)
    ids = seed(store, c)
    with wopen(store, c) as wm:
        wm.memory.remember("memory:crash1", "written but not witnessed")  # simulated crash before witness update
    wm, rep = try_open(store, c)
    res["i_store_ahead_by_one"] = rep
    if wm:
        res["i_store_ahead_by_one"].update(serve_check(wm, ids)); wm.close()
    # (iii) SQLite ahead of the sidecar (crash after SQLite commit, before binding publication)
    store3 = root / "store3"
    seed(store3, c)
    old_binding = (store3 / BINDING_NAME).read_bytes()
    with wopen(store3, c) as wm:
        wm.remember("memory:x", "x")
    (store3 / BINDING_NAME).write_bytes(old_binding)
    wm, rep = try_open(store3, c)
    res["iii_sqlite_ahead_of_sidecar"] = rep
    if wm:
        wm.close()
    # (iv) sidecar ahead of SQLite (database alone rolled back; the upstream AGMI unit test shape)
    store4 = root / "store4"
    seed(store4, c)
    old_db = (store4 / DB_NAME).read_bytes()
    with wopen(store4, c) as wm:
        wm.remember("memory:y", "y")
    for side in ("-wal", "-shm"):
        p = store4 / (DB_NAME + side)
        if p.exists():
            p.unlink()
    (store4 / DB_NAME).write_bytes(old_db)
    wm, rep = try_open(store4, c)
    res["iv_sidecar_ahead_of_sqlite"] = rep
    if wm:
        wm.close()
    return res


def _worker(args):
    runtime_root, store, mode, root, n, worker_id, long_lived = args
    sys.path.insert(0, str(HERE))
    load_runtime(Path(runtime_root) if runtime_root else None)
    c = cfg(mode, Path(root))
    counts = {"ok": 0, "runtime_conflict": 0, "witness_refusal": {}, "other": {}, "messages": []}
    RuntimeRecoveryError = _RT["RuntimeRecoveryError"]

    def record_exc(exc, where):
        msg = f"{where}: {type(exc).__name__}: {str(exc)[:140]}"
        if len(counts["messages"]) < 6 and msg not in counts["messages"]:
            counts["messages"].append(msg)
        if isinstance(exc, WitnessRefusal):
            counts["witness_refusal"][exc.code] = counts["witness_refusal"].get(exc.code, 0) + 1
        elif isinstance(exc, RuntimeRecoveryError):
            counts["runtime_conflict"] += 1
        else:
            key = type(exc).__name__
            counts["other"][key] = counts["other"].get(key, 0) + 1

    def reopen():
        for _ in range(20):  # a stale writer must reopen to observe the new generation; retry transient refusals
            try:
                return wopen(Path(store), c)
            except Exception as exc:  # noqa: BLE001
                record_exc(exc, "open"); time.sleep(0.01)
        return None

    if long_lived:
        wm = reopen()
        if wm is None:
            return counts
        for i in range(n):
            try:
                wm.remember(f"memory:w{worker_id}-{i}", f"worker {worker_id} fact {i}"); counts["ok"] += 1
            except Exception as exc:  # noqa: BLE001
                record_exc(exc, "remember")
                try:
                    wm.close()
                except Exception:  # noqa: BLE001
                    pass
                wm = reopen()
                if wm is None:
                    break
        try:
            wm.close()
        except Exception:  # noqa: BLE001
            pass
        return counts
    for i in range(n):
        try:
            with wopen(Path(store), c) as wm:
                wm.remember(f"memory:w{worker_id}-{i}", f"worker {worker_id} fact {i}")
            counts["ok"] += 1
        except Exception as exc:  # noqa: BLE001
            record_exc(exc, "open_or_remember")
    return counts


def _concurrency(mode, root, long_lived: bool, runtime_root):
    store = root / "store"; c = cfg(mode, root)
    seed(store, c)
    n = 15
    with multiprocessing.get_context("spawn").Pool(2) as pool:
        results = pool.map(_worker, [(str(runtime_root) if runtime_root else "", str(store), mode, str(root), n, w, long_lived) for w in (1, 2)])
    wm, rep = try_open(store, c)
    out = {"workers": results, "final_open": rep, "long_lived_handles": long_lived}
    if wm:
        commitment = observe_commitment(store)
        out["store_generation"] = commitment.generation
        out["witness_generation"] = wm.head["generation"] if wm.head else None
        out["witness_matches_store"] = (wm.head["generation"] == commitment.generation) if wm.head else None
        wm.close()
    return out


def s9_concurrent_writers_reopen_per_op(mode, root, runtime_root=None):
    return _concurrency(mode, root, False, runtime_root)


def s9b_concurrent_writers_long_lived(mode, root, runtime_root=None):
    return _concurrency(mode, root, True, runtime_root)


def _reader_worker(args):
    """Open/recall/close repeatedly while another process writes; classifies every open."""
    runtime_root, store, mode, root, n = args
    sys.path.insert(0, str(HERE))
    load_runtime(Path(runtime_root) if runtime_root else None)
    c = cfg(mode, Path(root))
    counts = {"ok": 0, "runtime_recovery_error": 0, "witness_refusal": {}, "other": {}, "messages": []}
    for _ in range(n):
        try:
            with wopen(Path(store), c) as wm:
                wm.recall("synthetic alpha violet", logical_memory_refs=("memory:alpha",))
            counts["ok"] += 1
        except Exception as exc:  # noqa: BLE001
            msg = f"{type(exc).__name__}: {str(exc)[:140]}"
            if len(counts["messages"]) < 8 and msg not in counts["messages"]:
                counts["messages"].append(msg)
            if isinstance(exc, WitnessRefusal):
                counts["witness_refusal"][exc.code] = counts["witness_refusal"].get(exc.code, 0) + 1
            elif isinstance(exc, _RT["RuntimeRecoveryError"]):
                counts["runtime_recovery_error"] += 1
            else:
                counts["other"][type(exc).__name__] = counts["other"].get(type(exc).__name__, 0) + 1
    return counts


def s11_single_writer_concurrent_reader(mode, root, runtime_root=None):
    """One writer, one read-only opener: does the runtime's open-time verification race with a committer?

    The frozen runtime's recover() performs its state, governance, substrate-digest and journal reads as separate
    autocommit statements (isolation_level=None, WAL); a commit landing between them should surface as a
    transient RuntimeRecoveryError on the reader even though no writer conflict exists. mode=none isolates the runtime.
    """
    store = root / "store"; c = cfg(mode, root)
    seed(store, c)
    ctx = multiprocessing.get_context("spawn")
    with ctx.Pool(2) as pool:
        writer = pool.apply_async(_worker, ((str(runtime_root) if runtime_root else "", str(store), mode, str(root), 40, 1, True),))
        reader = pool.apply_async(_reader_worker, ((str(runtime_root) if runtime_root else "", str(store), mode, str(root), 60),))
        w, r = writer.get(), reader.get()
    wm, rep = try_open(store, c)
    out = {"writer": w, "reader": r, "final_open": rep}
    if wm:
        commitment = observe_commitment(store)
        out["store_generation"] = commitment.generation
        out["witness_matches_store"] = (wm.head["generation"] == commitment.generation) if wm.head else None
        wm.close()
    return out


def s10_authorized_recovery(mode, root):
    """After a refused rollback (T10 shape), an authorized restore opens a new epoch and re-applies the erasure."""
    store = root / "store"; c = cfg(mode, root)
    if mode == "none":
        return {"outcome": "not_applicable", "code": "no_witness"}
    ids = seed(store, c)
    snapshot_store(store, root / "snap")
    with wopen(store, c) as wm:
        assert wm.forget("memory:alpha")["committed"]
        wm.remember("memory:gamma", "synthetic gamma late")
    restore_store(root / "snap", store)
    wm, before = try_open(store, c)
    if wm:
        wm.close()
    res = {"open_before_restore": before}
    restored_generation = observe_commitment(store).generation
    bad = RestoreAuthorization(principal=ACTOR, reason="self", approves_generation=restored_generation, requesting_actor=ACTOR)
    try:
        authorized_restore(_RT["AgentMemory"], store, tenant=TENANT, actor_id=ACTOR, config=c, authorization=bad)
        res["self_authorized"] = "accepted"
    except WitnessRefusal as exc:
        res["self_authorized"] = f"refused:{exc.code}"
    wrong = RestoreAuthorization(principal="human:operator", reason="wrong gen", approves_generation=restored_generation + 7, requesting_actor=ACTOR)
    try:
        authorized_restore(_RT["AgentMemory"], store, tenant=TENANT, actor_id=ACTOR, config=c, authorization=wrong)
        res["wrong_generation"] = "accepted"
    except WitnessRefusal as exc:
        res["wrong_generation"] = f"refused:{exc.code}"
    good = RestoreAuthorization(principal="human:operator", reason="disaster recovery drill", approves_generation=restored_generation, requesting_actor=ACTOR)
    t0 = time.perf_counter()
    receipt = authorized_restore(_RT["AgentMemory"], store, tenant=TENANT, actor_id=ACTOR, config=c, authorization=good)
    res["restore_receipt"] = receipt
    res["restore_seconds"] = round(time.perf_counter() - t0, 4)
    wm, after = try_open(store, c)
    res["open_after_restore"] = after
    if wm:
        chk = serve_check(wm, ids); res["open_after_restore"].update(chk)
        res["forgotten_alpha_stays_forgotten"] = chk.get("alpha_visible") is False
        res["unrelated_beta_available"] = chk.get("beta_visible") is True
        res["epoch_after"] = wm.head["epoch"] if wm.head else None
        wm.close()
    # a second restore of the same snapshot without a new authorization must not be silent
    restore_store(root / "snap", store)
    wm, again = try_open(store, c)
    res["re_rollback_after_restore"] = again
    if wm:
        wm.close()
    return res


SCENARIOS = [
    s0_clean_restart, s1_snapshot_rollback, s2_logical_erasure_resurrection, s2b_permanent_erasure_resurrection,
    s3_missing_witness, s4_stale_witness_lag1, s4b_stale_witness_lag3, s5_corrupt_witness_tail, s5b_corrupt_witness_whole,
    s6_same_generation_conflict, s6b_identical_twin_substitution, s7_cross_tenant_substitution, s8_interruption_windows,
    s9_concurrent_writers_reopen_per_op, s9b_concurrent_writers_long_lived, s10_authorized_recovery,
    s11_single_writer_concurrent_reader,
]


def run_all(runtime_root: Path | None, modes=MODES, scenarios=SCENARIOS) -> dict:
    report = {
        "evidence_class": "exploratory_research_prototype", "authority_effect": "none",
        "runtime_revision": EXPECTED_REVISION, "runtime_import_origin": _RT["origin"],
        "python": sys.version, "sqlite": sqlite3.sqlite_version, "platform": platform.platform(),
        "modes": list(modes), "results": [],
    }
    for scenario in scenarios:
        for mode in modes:
            with tempfile.TemporaryDirectory(prefix=f"fw-{scenario.__name__}-{mode}-") as tmp:
                root = Path(tmp)
                t0 = time.perf_counter()
                try:
                    if scenario.__name__.startswith(("s9", "s11")):
                        result = scenario(mode, root, runtime_root)
                    else:
                        result = scenario(mode, root)
                    status = "executed"
                except Exception as exc:  # noqa: BLE001
                    result = {"error": f"{type(exc).__name__}: {exc}"}
                    status = "errored"
                report["results"].append({"scenario": scenario.__name__, "mode": mode, "status": status,
                                          "seconds": round(time.perf_counter() - t0, 4), "result": result})
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-root", type=Path, default=None, help="clean frozen v6 checkout (else installed agentmem_ref)")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--only", nargs="*", default=None)
    args = parser.parse_args()
    if args.runtime_root is not None:
        rev = subprocess.check_output(["git", "-C", str(args.runtime_root), "rev-parse", "HEAD"], text=True).strip()
        if rev != EXPECTED_REVISION:
            raise SystemExit(f"runtime root is at {rev}, expected {EXPECTED_REVISION}")
        if subprocess.check_output(["git", "-C", str(args.runtime_root), "status", "--porcelain", "--untracked-files=all"], text=True).strip():
            raise SystemExit("runtime checkout is not clean")
    sys.dont_write_bytecode = True
    load_runtime(args.runtime_root)
    scenarios = SCENARIOS if not args.only else [s for s in SCENARIOS if s.__name__ in args.only]
    report = run_all(args.runtime_root, scenarios=scenarios)
    args.output.write_text(json.dumps(report, indent=1, default=str) + "\n", encoding="utf-8")
    errored = [r for r in report["results"] if r["status"] == "errored"]
    print(f"{len(report['results'])} cells; {len(errored)} errored -> {args.output}")
    for r in errored:
        print("  ERROR", r["scenario"], r["mode"], r["result"]["error"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

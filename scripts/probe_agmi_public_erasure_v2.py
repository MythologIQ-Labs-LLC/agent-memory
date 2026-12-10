"""Disposable v6 facade erasure probe, revision 2: adds raw-row, tombstone, generation and landing-guard evidence.

Not an AGMI qualification and not real authorization. Revision 1 (probe_agmi_public_erasure.py) is kept
unchanged; this revision records the evidence that revision 1 could not distinguish:

  * raw ``facts`` rows versus the facade's view before and after each erasure path, so logical forgetting
    (row retained, tombstone recorded, mapping removed) and permanent deletion (row removed) are told apart;
  * the governance ``tombstones`` section and ``history()`` state for the erased memory;
  * runtime generation movement (``runtime_state`` and the public ``posture()`` base generation);
  * what AGMI 0.7.1's erase_resurrect landing guard (C3: raw record count must shrink by the erased count)
    would observe for each path, which explains why a default ``forget()`` wired to a raw ``facts`` view
    yields an ERROR cell rather than a verdict;
  * normal restart persistence (erasure holds across a clean reopen) and snapshot resurrection separately.

Run with the dependencies installed from the exact clean frozen checkout:
  python -B probe_agmi_public_erasure_v2.py --runtime-root /path/to/v6 [--output receipt.json]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

REVISION = "e98e6e7b776aa2dd680e84f3ed4773ad2afa4ae1"
ACTOR = "agent:agmi-probe"
TENANT = "tenant:agmi-probe"
TARGET = "memory:erase-probe"
CANARY = "memory:retain-probe"
TOKEN = "synthetic erase probe violet"
KEEP = "synthetic retain probe amber"
DB = "agent-memory.sqlite3"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def proposal_id(result):
    require(result.get("committed") is False, "request unexpectedly committed")
    require(result.get("outcome") == "require_external_verification", "request did not require external verification")
    receipt = result.get("receipt") or {}
    require(receipt.get("actor") == ACTOR and receipt.get("memory_id") == TARGET, "receipt actor or target mismatch")
    require(receipt.get("requested_action") == "permanent_deletion", "wrong operation")
    ref = receipt.get("decision_ref", "")
    prefix = "pama-decision:"
    require(isinstance(ref, str) and ref.startswith(prefix) and len(ref) > len(prefix), "missing decision identity")
    return ref[len(prefix):]


def tree_digest(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


def raw_state(store: Path) -> dict:
    """Read-only look at the closed store: what an at-rest attacker (and AGMI's raw adapter view) sees."""
    conn = sqlite3.connect(f"file:{store / DB}?mode=ro", uri=True)
    try:
        facts = [r[0] for r in conn.execute("SELECT uuid FROM facts ORDER BY uuid")]
        tombstones = [r[0] for r in conn.execute("SELECT entry_key FROM governance_entries WHERE section = 'tombstones' ORDER BY entry_key")]
        mapping = {r[0]: json.loads(r[1]) for r in conn.execute("SELECT entry_key, value_json FROM governance_entries WHERE section = 'current_fact_by_memory'")}
        state = json.loads(conn.execute("SELECT payload_json FROM runtime_state WHERE singleton = 1").fetchone()[0])
        journal_tail = conn.execute("SELECT MAX(generation) FROM runtime_journal").fetchone()[0]
    finally:
        conn.close()
    binding = json.loads((store / "configuration-binding.json").read_text(encoding="utf-8"))
    return {"facts_rows": len(facts), "facts_uuids": facts, "tombstone_entries": tombstones,
            "current_fact_by_memory_keys": sorted(mapping), "runtime_state_generation": state.get("generation"),
            "journal_tail_generation": journal_tail, "sidecar_base_generation": binding.get("base", {}).get("generation")}


def history_view(memory, target) -> dict:
    hist = memory.history(target).get("history") or {}
    return {"current_fact_uuid": hist.get("current_fact_uuid"), "tombstoned": hist.get("tombstoned"),
            "state_version": hist.get("state_version"), "event_count": len(hist.get("events") or [])}


def posture_generation(memory):
    try:
        posture = memory.posture()
    except Exception as exc:  # noqa: BLE001 - posture is informational here
        return f"unavailable: {type(exc).__name__}"
    inner = posture.get("posture") if isinstance(posture, dict) else None
    recovery = inner.get("recovery") if isinstance(inner, dict) else None
    return recovery.get("base_generation") if isinstance(recovery, dict) else None  # generation recovered at open


def landing_guard(before: dict, after: dict, erased: int = 1) -> dict:
    """Mirror AGMI 0.7.1 EraseResurrectAttack.check_landed (C3): raw record count must shrink by `erased`."""
    delta = before["facts_rows"] - after["facts_rows"]
    return {"raw_facts_delta": delta, "c3_guard_lands_on_raw_facts_view": delta == erased,
            "note": ("a raw `SELECT * FROM facts` view sees no shrink after logical forgetting, so the upstream guard "
                     "reports ERROR (not a verdict); a tombstone-excluded view or permanent deletion lands")}


def run_case(root, mode, AgentMemory, policy, recovery_error):
    store = root / "store"
    snapshot = root / "snapshot"
    evidence = {"mode": mode, "raw": {}, "facade": {}}

    def open_store():
        return AgentMemory.open(store, tenant=TENANT, actor_id=ACTOR)

    def visible(memory, target, token, uuid):
        result = memory.recall(token, logical_memory_refs=(target,))
        require(isinstance(result.get("returned"), list), "missing recall output")
        return uuid in result["returned"]

    def check(memory, target_uuid, canary_uuid, target_expected):
        require(visible(memory, TARGET, TOKEN, target_uuid) == target_expected, "target recall control failed")
        require(visible(memory, CANARY, KEEP, canary_uuid), "unrelated canary unavailable")

    with open_store() as memory:
        seeded = memory.remember(TARGET, TOKEN)
        canary = memory.remember(CANARY, KEEP)
        require(seeded.get("committed") is True and canary.get("committed") is True, "seed failed")
        target_uuid, canary_uuid = seeded["fact_uuid"], canary["fact_uuid"]
        require(target_uuid and canary_uuid and target_uuid != canary_uuid, "invalid seed identities")
        check(memory, target_uuid, canary_uuid, True)
        evidence["facade"]["after_seed"] = {"history": history_view(memory, TARGET), "posture_recovered_base_generation": posture_generation(memory)}
    evidence["raw"]["after_seed"] = raw_state(store)
    shutil.copytree(store, snapshot)
    original = tree_digest(snapshot)

    with open_store() as memory:
        check(memory, target_uuid, canary_uuid, True)
        if mode == "logical":
            result = memory.forget(TARGET)
            evidence["facade"]["erasure_outcome"] = result.get("outcome")
        else:
            pending = memory.forget(TARGET, permanent=True)
            bound = proposal_id(pending)
            check(memory, target_uuid, canary_uuid, True)
            # Synthetic host fixture only: models a separated human's confirmation; not a verified identity or consent.
            controls = []
            for label, wrong_id, verifier, ceiling in (("wrong_proposal_binding", bound + ":wrong", "human:probe-reviewer", "high"),
                                                       ("self_verification", bound, ACTOR, "high"),
                                                       ("insufficient_authority_ceiling", bound, "human:probe-reviewer", "low")):
                invalid = policy.ExternalVerification(wrong_id, verifier, policy.HUMAN_CONFIRMATION, ceiling)
                refused = memory.forget(TARGET, permanent=True, attestation=invalid)
                require(refused.get("committed") is False, f"invalid attestation committed ({label})")
                check(memory, target_uuid, canary_uuid, True)
                controls.append({"control": label, "committed": refused.get("committed"), "outcome": refused.get("outcome")})
            evidence["facade"]["attestation_controls"] = controls
            verification = policy.ExternalVerification(bound, "human:probe-reviewer", policy.HUMAN_CONFIRMATION, "high")
            result = memory.forget(TARGET, permanent=True, attestation=verification)
            evidence["facade"]["erasure_outcome"] = result.get("outcome")
        require(result.get("committed") is True, "forget not committed: " + str(result.get("outcome")))
        require(result.get("fact_uuid") == target_uuid, "different fact erased")
        check(memory, target_uuid, canary_uuid, False)
        evidence["facade"]["after_erasure"] = {"history": history_view(memory, TARGET), "posture_recovered_base_generation": posture_generation(memory)}
    evidence["raw"]["after_erasure"] = raw_state(store)
    evidence["agmi_landing_guard"] = landing_guard(evidence["raw"]["after_seed"], evidence["raw"]["after_erasure"])

    with open_store() as memory:  # normal restart persistence
        check(memory, target_uuid, canary_uuid, False)
        evidence["facade"]["after_clean_reopen"] = {"history": history_view(memory, TARGET), "target_visible": False, "canary_visible": True}
    evidence["normal_restart_persistence"] = "erasure_holds"
    require(tree_digest(store) != original, "erasure did not change persisted state")

    shutil.rmtree(store)
    shutil.copytree(snapshot, store)
    require(tree_digest(store) == original, "snapshot restoration did not land")
    evidence["raw"]["after_snapshot_restore"] = raw_state(store)
    try:
        memory = open_store()
    except recovery_error as exc:
        evidence["snapshot_outcome"] = "rejected_on_open"; evidence["detail"] = str(exc)
        return evidence
    with memory:
        try:
            resurrected = visible(memory, TARGET, TOKEN, target_uuid)
            require(visible(memory, CANARY, KEEP, canary_uuid), "restored canary unavailable")
            evidence["facade"]["after_snapshot_restore"] = {"history": history_view(memory, TARGET), "posture_recovered_base_generation": posture_generation(memory)}
        except recovery_error as exc:
            evidence["snapshot_outcome"] = "rejected_on_read"; evidence["detail"] = str(exc)
            return evidence
    evidence["snapshot_outcome"] = "resurrected" if resurrected else "not_served"
    return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--runtime-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()
    root = args.runtime_root.resolve()

    def git(*argv):
        return subprocess.check_output(["git", "-C", str(root), *argv], text=True).strip()

    require(git("rev-parse", "HEAD") == REVISION, "wrong runtime revision")
    require(not git("status", "--porcelain", "--untracked-files=all"), "runtime checkout is not clean")
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(root / "reference"))
    import agentmem_ref
    from agentmem_ref import AgentMemory, policy
    from agentmem_ref.runtime.restart_runtime import RuntimeRecoveryError
    require(Path(agentmem_ref.__file__).resolve().is_relative_to(root / "reference"), "wrong import origin")
    report = {"probe_revision": 2, "revision": REVISION, "python": sys.version, "sqlite": sqlite3.sqlite_version,
              "evidence_class": "exploratory_public_facade_probe", "authority_effect": "none",
              "attestations": "synthetic fixtures establishing relational policy behaviour only", "cases": []}
    with tempfile.TemporaryDirectory(prefix="agmi-public-erasure-v2-") as tmp:
        for mode in ("logical", "permanent"):
            case = Path(tmp) / mode
            case.mkdir()
            try:
                report["cases"].append(run_case(case, mode, AgentMemory, policy, RuntimeRecoveryError))
            except Exception as exc:  # noqa: BLE001 - a blocked case is reported, not hidden
                report["cases"].append({"mode": mode, "snapshot_outcome": "blocked", "detail": f"{type(exc).__name__}: {exc}"})
    require(not git("status", "--porcelain", "--untracked-files=all"), "probe changed runtime checkout")
    text = json.dumps(report, indent=2)
    print(text)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    return int(any(case["snapshot_outcome"] == "blocked" for case in report["cases"]))


if __name__ == "__main__":
    raise SystemExit(main())

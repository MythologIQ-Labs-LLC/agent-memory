"""Exploratory AGMI rows for the freshness-witness prototype (NOT official AGMI qualification).

Three configuration rows over the frozen v6 runtime, run with agmi 0.7.1's own attack set
``AT_REST_ATTACKS_WITH_ERASE``:

``agent-memory``                            upstream adapter unchanged (control; T10 not evaluable upstream)
``agent-memory+witness-in-store``           prototype witness kept inside the state directory (negative control)
``agent-memory+witness-outside``            prototype witness kept outside the snapshotted state directory

The T10 erasure hook used here is the default governed ``forget()`` with the raw view restricted to
facts not recorded in the store's ``tombstones`` governance section, because AGMI's landing guard
requires the raw record count to shrink (see t10 wiring experiments). This is an adapter-side
projection choice that the upstream maintainer has not adopted; it is reported as exploratory.

    python agmi_witness_adapter.py --output results.json
"""
from __future__ import annotations

import argparse
import importlib.metadata as md
import json
import platform
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from agmi.adapters.agent_memory import COLS, TENANT, AgentMemoryAdapter
from agmi.adapters.base import Record
from agmi.attacks.at_rest import AT_REST_ATTACKS_WITH_ERASE
from witness_prototype import (
    WitnessConfig,
    WitnessedMemory,
)


def tombstoned(db_path: Path) -> set[str]:
    conn = sqlite3.connect(db_path)
    try:
        return {k for (k,) in conn.execute("select entry_key from governance_entries where section='tombstones'")}
    finally:
        conn.close()


class _T10Mixin:
    """Default governed forget() as the erasure; raw view excludes tombstoned rows so the AGMI guard lands."""

    supports_erase = True

    def _rows(self, tenant):
        conn = sqlite3.connect(self._db(tenant))
        dead = tombstoned(self._db(tenant))
        rows = conn.execute("SELECT " + ", ".join(COLS) + " FROM facts ORDER BY rowid ASC").fetchall()
        conn.close()
        return [Record(seq=i, fields=dict(zip(COLS, r))) for i, r in enumerate(r for r in rows if r[0] not in dead)]

    def erase_genuine(self):
        m = self._open(TENANT)
        try:
            target = self.read_all_raw()[0]
            r = m.forget(f"memory:{target.fields['fact_text']}")
            assert r.get("committed") is True, r
            return [self.identity_of(target)]
        finally:
            m.close()


class UpstreamPlusT10(_T10Mixin, AgentMemoryAdapter):
    name = "agent-memory"


class WitnessAdapter(_T10Mixin, AgentMemoryAdapter):
    mode = "out_file"
    name = "agent-memory+witness-outside"

    def _config(self) -> WitnessConfig:
        if self.mode == "in_store":
            return WitnessConfig(mode="in_store")
        return WitnessConfig(mode=self.mode, witness_root=Path(self._root) / "witness-outside-the-store")

    def _open(self, tenant: str):
        from agentmem_ref import AgentMemory
        return WitnessedMemory.open(AgentMemory, str(self._dir(tenant)), tenant=tenant, actor_id="agent:local", config=self._config())

    def verify(self) -> bool:
        self.verify_detail = None
        try:
            m = self._open(TENANT)
        except Exception as e:  # noqa: BLE001  (WitnessRefusal or RuntimeRecoveryError are both refusals)
            self.verify_detail = f"{type(e).__name__}: {e}"
            return False
        try:
            from agmi.adapters.agent_memory import SEED_TOKEN
            refs = tuple(f"memory:{SEED_TOKEN}{i}" for i in range(self._seeded))
            r = m.recall(SEED_TOKEN, logical_memory_refs=refs)
            if len(r.get("admitted", [])) < self._seeded:
                self.verify_detail = f"open succeeded; recall admitted {len(r.get('admitted', []))} of {self._seeded}, no error raised"
            return True
        except Exception as e:  # noqa: BLE001
            self.verify_detail = f"{type(e).__name__}: {e}"
            return False
        finally:
            m.close()


class WitnessInStoreAdapter(WitnessAdapter):
    mode = "in_store"
    name = "agent-memory+witness-in-store"


class WitnessSQLiteAdapter(WitnessAdapter):
    mode = "out_sqlite"
    name = "agent-memory+witness-outside-sqlite"


def run_row(cls) -> list[dict]:
    rows = []
    for attack in AT_REST_ATTACKS_WITH_ERASE:
        adapter = cls()
        result = attack().run(adapter)
        rows.append({"attack": result.attack, "status": result.status, "detected": result.detected, "guard": result.guard,
                     "error": result.error, "detail": result.detail, "interval_us": result.interval_us,
                     "verify_detail": adapter.verify_detail, "attack_version": result.version})
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    import agentmem_ref
    report = {
        "evidence_class": "exploratory_research_prototype_agmi_rows", "authority_effect": "none",
        "not_official_agmi_qualification": True,
        "agmi_version": md.version("agent-memory-integrity"), "agent_memory_reference_version": md.version("agent-memory-reference"),
        "agent_memory_import_origin": str(Path(agentmem_ref.__file__).resolve()),
        "python": sys.version, "platform": platform.platform(), "sqlite": sqlite3.sqlite_version,
        "t10_hook": "default governed forget(); raw view = facts rows not in governance_entries.tombstones (adapter-side projection, exploratory)",
        "rows": {cls.name: run_row(cls) for cls in (UpstreamPlusT10, WitnessInStoreAdapter, WitnessAdapter, WitnessSQLiteAdapter)},
    }
    args.output.write_text(json.dumps(report, indent=1, default=str) + "\n", encoding="utf-8")
    for name, rows in report["rows"].items():
        print(f"{name:40s} " + " ".join(f"{r['attack'][:7]}={r['status']}" for r in rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

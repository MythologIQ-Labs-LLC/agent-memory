"""A memory pruned under the pre-v7 runtime can still be permanently deleted (Codex review on #836).

Tombstones written before #786 carry no ``state_version``. Escalating such a pruning to
``permanent_deletion`` read ``record['state_version']`` and raised ``KeyError``; the governed
transaction rolled back, so the memory stayed pruned and recoverable instead of erased.

The store is byte-frozen, produced by the v6-era runtime at 02204983
(``reference/fixtures/786-v6-pruned-store``). It is copied before it is opened.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from agentmem_ref import AgentMemory
from agentmem_ref.api import contract
from tests.test_644_combined_independent import _evidence

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "786-v6-pruned-store"
MANIFEST = json.loads((FIXTURE / "MANIFEST.json").read_text(encoding="utf-8"))
TENANT, SCOPE = MANIFEST["tenant"], MANIFEST["scope"]


class V6PrunedMemoryEscalation(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "store"
        shutil.copytree(FIXTURE / "store", self.root)

    def open(self):
        memory = AgentMemory.open(self.root, tenant=TENANT, actor_id="agent:legacy", scope=SCOPE,
                                  purpose="786 v6 pruned store")
        self.addCleanup(lambda: memory.closed or memory.close())
        return memory

    def test_fixture_bytes_are_the_frozen_ones(self):
        for name, digest in MANIFEST["stores"]["store"]["files"].items():
            self.assertEqual(hashlib.sha256((FIXTURE / "store" / name).read_bytes()).hexdigest(), digest, name)

    def test_the_v6_tombstone_carries_no_state_version(self):
        memory = self.open()
        (fact_uuid, record), = memory.runtime.adapter._tombstones.items()
        self.assertEqual(record["mode"], "pruning")
        self.assertNotIn("state_version", record)
        self.assertIsNotNone(memory.runtime.adapter._substrate.get_fact(fact_uuid))

    def test_permanent_deletion_escalates_and_erases_the_pruned_memory(self):
        memory = self.open()
        adapter = memory.runtime.adapter
        (fact_uuid, before), = adapter._tombstones.items()
        envelope = memory._proposal(target_reference=before["memory_id"], operation="permanent_deletion",
                                    current_strength="reinforced", proposed_strength="not_applicable",
                                    reversibility="irreversible", risk_class="low")
        with memory.runtime.serialization_lock:
            out = memory.runtime.durable_runtime.governed_delete(
                contract.proposal_from_envelope(envelope), fact_uuid, evidence=_evidence(SCOPE, TENANT))
        self.assertTrue(out.committed, out.refusal)
        # a pre-recording tombstone reads as version 0, as public_deleted_version reads it
        self.assertEqual(out.receipt["after_state"], "v0")
        after = dict(adapter.tombstone(fact_uuid))
        self.assertEqual((after["mode"], after["reversible"]), ("permanent_deletion", False))
        self.assertEqual(after["deleted_at"], before["deleted_at"])
        self.assertIsNone(adapter._substrate.get_fact(fact_uuid))
        memory.close()
        reopened = self.open()
        self.assertIsNone(reopened.runtime.adapter._substrate.get_fact(fact_uuid))
        self.assertEqual(dict(reopened.runtime.adapter.tombstone(fact_uuid))["mode"], "permanent_deletion")


if __name__ == "__main__":
    unittest.main()

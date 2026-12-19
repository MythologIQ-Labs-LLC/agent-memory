"""Fault containment for the facade-owned durable recall boundary (#816)."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import unittest

from agentmem_ref import AgentMemory


class FacadeRecallBoundaryTests(unittest.TestCase):
    def test_direct_adapter_recall_refuses_before_audit_and_reopens_cleanly(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with AgentMemory.open(root) as memory:
                retained = memory.remember("memory:example", "The notebook is blue.")
                self.assertTrue(retained["committed"])
                adapter = memory.runtime.adapter
                before_events = len(adapter.events)
                before_binding = adapter.checkpoint_substrate().read_runtime_binding()
                with memory.runtime.serialization_lock:
                    with self.assertRaisesRegex(RuntimeError, "facade-owned.*AgentMemory.recall"):
                        adapter.governed_recall("notebook", memory._handle_recall_context())
                self.assertEqual(len(adapter.events), before_events)
                self.assertEqual(adapter.checkpoint_substrate().read_runtime_binding(), before_binding)
            with AgentMemory.open(root) as recovered:
                self.assertIn(retained["fact_uuid"], recovered.recall("notebook")["admitted"])

    def test_supported_public_and_durable_recall_keep_working_after_recovery(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with AgentMemory.open(root) as memory:
                retained = memory.remember("memory:example", "The notebook is blue.")
                self.assertTrue(retained["committed"])
                self.assertIn(retained["fact_uuid"], memory.recall("notebook")["admitted"])
                durable = memory.runtime.recall("notebook", memory._handle_recall_context())
                self.assertIn(retained["fact_uuid"], durable.admitted)
            with AgentMemory.open(root) as recovered:
                self.assertIn(retained["fact_uuid"], recovered.recall("notebook")["admitted"])
                with self.assertRaisesRegex(RuntimeError, "facade-owned"):
                    recovered.runtime.adapter.governed_recall("notebook", recovered._handle_recall_context())
            with AgentMemory.open(root) as recovered_again:
                self.assertIn(retained["fact_uuid"], recovered_again.recall("notebook")["admitted"])


    def test_transaction_posture_is_thread_local_and_cleared_on_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with AgentMemory.open(root) as memory:
                retained = memory.remember("memory:example", "The notebook is blue.")
                self.assertTrue(retained["committed"])
                adapter = memory.runtime.adapter
                context = memory._handle_recall_context()
                durable = memory.runtime.durable_runtime

                def operation():
                    with ThreadPoolExecutor(max_workers=1) as worker:
                        future = worker.submit(adapter.governed_recall, "notebook", context)
                        with self.assertRaisesRegex(RuntimeError, "facade-owned"):
                            future.result(timeout=3)
                    self.assertIn(retained["fact_uuid"], adapter.governed_recall("notebook", context).admitted)
                    raise ValueError("rollback control")

                with self.assertRaisesRegex(ValueError, "rollback control"):
                    durable.run_governed_read(operation)
                with self.assertRaisesRegex(RuntimeError, "facade-owned"):
                    adapter.governed_recall("notebook", context)
                self.assertIn(retained["fact_uuid"], memory.recall("notebook")["admitted"])
            with AgentMemory.open(root) as recovered:
                self.assertIn(retained["fact_uuid"], recovered.recall("notebook")["admitted"])


if __name__ == "__main__":
    unittest.main()

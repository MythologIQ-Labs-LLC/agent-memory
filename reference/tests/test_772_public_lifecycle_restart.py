"""#772 ordinary public write/read lifecycle consistency, SQLite profile.

Synthetic same-scope facts only. Checks lexical retrieval and public history
across genuine remember, reviewed correction, pruning and reviewed dispute,
including durable reopen. No direct database writes or artificial seeding.
"""
import tempfile
from pathlib import Path
import unittest

from agentmem_ref import AgentMemory
from agentmem_ref.memory import procedural_memory as pm

TENANT = "tenant:performance"
SCOPE = "project:performance"

def evidence():
    skill = pm.SkillArtifact(
        skill_id="skill:performance-review", version=1,
        purpose="Review routine synthetic memory lifecycle",
        scope=SCOPE, isolation_domain_refs=(TENANT, SCOPE),
        required_isolation_domain_refs=(TENANT, SCOPE),
        procedure_markdown="# check\nCompare the synthetic fixture to its current observation.",
        provenance_refs=("evidence:synthetic-lifecycle",),
    )
    return pm.evidence_for(skill)


class PublicLifecycleRestart(unittest.TestCase):
    def open(self, path):
        return AgentMemory.open(path, tenant=TENANT, scope=SCOPE, actor_id="agent:performance",
                                purpose="ordinary synthetic lifecycle", semantic_retrieval="off",
                                recall_control="off")

    def check_retrieval(self, memory, query, present=None, absent=()):
        result = memory.recall(query)
        if present:
            self.assertIn(present, result["admitted"], query)
        for ref in absent:
            self.assertNotIn(ref, result["admitted"], query)
        return tuple(result["admitted"]), tuple(result["returned"])

    def test_ordinary_index_and_history_follow_governed_lifecycle_after_reopen(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "store"
            memory = self.open(path)

            def remember(target, text, **kwargs):
                result = memory.remember(target, text, **kwargs)
                self.assertTrue(result["committed"], result)
                return result["fact_uuid"]

            # All records are ordinary public writes, not a bulk fixture seeder.
            for i in range(128):
                remember(f"memory:note-{i}", f"Routine synthetic notebook entry {i}.")
            old = remember("memory:correction", "The quartz notebook color is crimson.")
            forgotten = remember("memory:forget", "Saffron is the spare notebook label.")
            disputed = remember("memory:dispute", "Copper is the binder clip color.")
            unchanged = remember("memory:control", "Jasmine is the sample bookmark label.")
            self.check_retrieval(memory, "quartz crimson notebook color", present=old)
            self.check_retrieval(memory, "saffron spare notebook label", present=forgotten)
            self.check_retrieval(memory, "copper binder clip color", present=disputed)
            self.check_retrieval(memory, "jasmine sample bookmark label", present=unchanged)

            correction = memory.correct("memory:correction", "The quartz notebook color is turquoise.",
                                        evidence=evidence(), risk_class="low")
            self.assertTrue(correction["committed"], correction)
            current = correction["fact_uuid"]
            self.assertNotEqual(current, old)
            pruning = memory.forget("memory:forget", evidence=evidence())
            self.assertTrue(pruning["committed"], pruning)
            dispute = memory.dispute("memory:dispute", fact_uuid=disputed, evidence=evidence(), risk_class="low")
            self.assertTrue(dispute["committed"], dispute)

            def snapshot():
                results = {
                    "correction": self.check_retrieval(memory, "quartz turquoise notebook color", current, (old,)),
                    "old": self.check_retrieval(memory, "quartz crimson notebook color", absent=(old,)),
                    "forget": self.check_retrieval(memory, "saffron spare notebook label", absent=(forgotten,)),
                    "dispute": self.check_retrieval(memory, "copper binder clip color", absent=(disputed,)),
                    "control": self.check_retrieval(memory, "jasmine sample bookmark label", unchanged),
                }
                expected = (("correction", current, 2, False), ("forget", None, 2, True),
                            ("dispute", disputed, 2, False), ("control", unchanged, 1, False))
                lifecycle = {}
                for key, ref, version, tombstoned in expected:
                    h = memory.history(f"memory:{key}")["history"]
                    value = (h["current_fact_uuid"], h["state_version"], h["tombstoned"])
                    self.assertEqual(value, (ref, version, tombstoned), key)
                    lifecycle[key] = value
                return results, lifecycle

            try:
                before = snapshot()
                memory.close()
                memory = self.open(path)
                self.assertEqual(snapshot(), before)
            finally:
                memory.close()

if __name__ == "__main__":
    unittest.main()

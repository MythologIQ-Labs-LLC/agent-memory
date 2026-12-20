"""Reproduce this candidate's ordinary same-slot write/reopen evidence.

Run with PYTHONPATH=reference from the exact source checkout, not main/v7.
"""
import json
import tempfile

from agentmem_ref import AgentMemory

with tempfile.TemporaryDirectory() as root:
    opts = dict(tenant="tenant:596-candidate", actor_id="agent:596-candidate",
                scope="project:596-candidate", purpose="ordinary proposition persistence")
    with AgentMemory.open(root, **opts) as memory:
        base = memory.remember("memory:preference-base", "I prefer peppermint tea.", observed_at="2026-12-19")
        candidate = memory.remember("memory:preference-prefaced", "Yes, I prefer peppermint tea.", observed_at="2026-12-19")
        assert base["committed"] and candidate["committed"]
        before = memory.write_semantics(candidate["fact_uuid"])
        assert before["proposition"]["status"] == "known"
        assert before["authority_effect"] == "none"
        assert before["proposition"] == memory.write_semantics(base["fact_uuid"])["proposition"]
        assert all(not rel.get("proposal") for rel in before.get("relations", []))
        assert memory.history("memory:preference-base")["history"]["current_fact_uuid"] == base["fact_uuid"]
    with AgentMemory.open(root, **opts) as memory:
        after = memory.write_semantics(candidate["fact_uuid"])
        assert before == after
        assert memory.history("memory:preference-base")["history"]["current_fact_uuid"] == base["fact_uuid"]
        assert memory.history("memory:preference-prefaced")["history"]["current_fact_uuid"] == candidate["fact_uuid"]
        print(json.dumps({"both_committed": True, "reopen_identical": before == after,
                          "explicit_same_value": True, "no_proposal": True,
                          "original_current_identity_unchanged": True,
                          "authority_effect": after["authority_effect"],
                          "interpreter": after["interpreter"], "proposition": after["proposition"],
                          "relation_classifications": [rel["classification"] for rel in after.get("relations", [])]},
                         indent=2, sort_keys=True))

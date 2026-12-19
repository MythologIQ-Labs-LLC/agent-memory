"""#689: non-authoritative consolidation judgments in native maintenance."""
from dataclasses import replace
import unittest

from agentmem_ref import policy
from agentmem_ref.memory import metabolism as m
from tests._maintenance_run_cases import run_record
from agentmem_ref.memory.maintenance_run import (
    MetabolismMaintenanceContext, bind_metabolism_plan, plan_metabolism_maintenance, validate_run,
)


class ConsolidationVocabularyTests(unittest.TestCase):
    def sources(self):
        return (
            m.ConsolidationSource("memory:a", "fact:a", "current", ("tenant-a/project-a",),
                                  ("evidence:a",)),
            m.ConsolidationSource("memory:b", "fact:b", "current", ("tenant-a/project-a",),
                                  ("evidence:b",)),
        )

    def judgment(self, classification, *, refs=("fact:a", "fact:b"), evidence=("evidence:assessment",)):
        return m.ConsolidationJudgment(
            classification=classification, source_fact_refs=refs, evidence_refs=evidence,
            judge_ref="judge:explicit-review", judge_version="1",
        )

    def proposal(self, classification, *, sources=None, judgment=None):
        return m.propose_consolidation(
            self.sources() if sources is None else sources,
            method_ref="method:test", method_version="1",
            judgment=self.judgment(classification) if judgment is None else judgment,
        )

    def test_closed_judgments_have_non_destructive_recommendations(self):
        for classification, action in (
            ("redundant", "merge"), ("contradiction", "keep_separate"),
            ("obsolete", "keep_separate"), ("link", "promote"), ("unknown", "uncertain"),
        ):
            with self.subTest(classification=classification):
                proposal = self.proposal(classification)
                self.assertEqual(proposal.recommended_action, action)
                self.assertEqual(proposal.to_dict()["recommended_action"], action)
                self.assertEqual(proposal.to_dict()["judgment"]["claim_verification"], "not_performed")
                self.assertIn("evidence:assessment", proposal.evidence_refs)
                self.assertEqual(proposal.authority_effect, "none")
                self.assertEqual(proposal.certification_status, "not_established")

    def test_unknown_class_refuses(self):
        with self.assertRaises(m.MetabolismValidationError):
            self.judgment("delete")

    def test_binding_requires_exact_sources_and_provenance(self):
        with self.assertRaises(m.MetabolismValidationError):
            self.proposal("redundant", judgment=self.judgment("redundant", refs=("fact:a", "fact:c")))
        with self.assertRaises(m.MetabolismValidationError):
            self.judgment("link", evidence=())
        with self.assertRaises(m.MetabolismValidationError):
            self.judgment("link", refs=("fact:a", "fact:a"))

    def test_ineligible_sources_withhold_action(self):
        a, b = self.sources()
        for unsafe in (replace(b, disputed=True), replace(b, currentness="superseded"),
                       replace(b, scope_refs=("tenant-a/project-b",))):
            with self.subTest(source=unsafe):
                proposal = self.proposal("redundant", sources=(a, unsafe))
                self.assertFalse(proposal.eligible)
                self.assertEqual(proposal.recommended_action, "uncertain")

    def test_exception_evidence_withholds_merge_or_promotion(self):
        a, b = self.sources()
        for classification in ("redundant", "link"):
            with self.subTest(classification=classification):
                result = self.proposal(classification, sources=(replace(a, exception_refs=("exception:a",)), b))
                self.assertEqual(result.recommended_action, "uncertain")
                self.assertEqual(result.exception_refs, ("exception:a",))

    def test_order_independent_and_judgment_bound_identity(self):
        a, b = self.sources()
        first = self.proposal("redundant")
        reversed_input = self.proposal("redundant", sources=(b, a),
            judgment=self.judgment("redundant", refs=("fact:b", "fact:a")))
        self.assertEqual(first, reversed_input)
        self.assertNotEqual(first.proposal_ref, self.proposal("link").proposal_ref)
        self.assertNotEqual(first.proposal_ref, self.proposal("redundant",
            judgment=self.judgment("redundant", evidence=("evidence:other",))).proposal_ref)

    def test_legacy_proposal_bytes_are_unchanged_without_judgment(self):
        result = m.propose_consolidation(self.sources(), method_ref="method:test", method_version="1")
        self.assertIsNone(result.recommended_action)
        self.assertNotIn("judgment", result.to_dict())
        self.assertNotIn("recommended_action", result.to_dict())

    def context(self):
        return MetabolismMaintenanceContext(
            actor_id="agent:maintenance", charter_version="charter:maintenance:1", target_class=policy.M2,
            scope="tenant-a/project-a", downstream_authority=policy.A1, risk_class="low",
            tenant_ref="tenant-a", purpose="memory maintenance",
            isolation_domain_refs=("tenant-a/project-a",), required_isolation_domain_refs=("tenant-a/project-a",),
            project_ref="project-a",
        )

    def test_actual_maintenance_planner_never_converts_recommendation_to_operation(self):
        context = self.context()
        candidates = tuple(self.proposal(kind) for kind in ("redundant", "contradiction", "obsolete", "link", "unknown"))
        plan = plan_metabolism_maintenance((), context=context, consolidation_proposals=candidates)
        self.assertEqual(plan.authority_effect, "none")
        self.assertEqual(plan.planned_operations, ())
        self.assertEqual(plan.proposals, ())
        self.assertEqual(set(plan.proposal_refs), {candidate.proposal_ref for candidate in candidates})
        self.assertEqual({item.recommended_action for item in plan.consolidation_proposals},
                         {"merge", "keep_separate", "promote", "uncertain"})

    def test_typed_maintenance_record_preserves_claim_evidence_without_claiming_mutation(self):
        candidate = self.proposal("redundant")
        plan = plan_metabolism_maintenance((), context=self.context(), consolidation_proposals=(candidate,))
        original = run_record(planned_operations=("index_rebuild",), constituent_decisions=(),
                              housekeeping_only=True, semantic_memory_changed=False)
        bound = bind_metabolism_plan(original, plan)
        self.assertIn(candidate.proposal_ref, bound["proposal_refs"])
        self.assertIn("evidence:assessment", bound["source_evidence_refs"])
        self.assertNotIn("evidence:assessment", original["source_evidence_refs"])
        self.assertEqual(bound["planned_operations"], ["index_rebuild"])
        self.assertEqual(bound["constituent_decisions"], [])
        self.assertFalse(bound["semantic_memory_changed"])
        validate_run(bound, {})

    def test_recommendation_without_qualified_source_context_stays_uncertain(self):
        a, b = self.sources()
        candidate = self.proposal("redundant", sources=(replace(a, scope_refs=()), replace(b, scope_refs=())))
        self.assertEqual(candidate.recommended_action, "uncertain")

    def test_typed_plan_requires_matching_declared_maintenance_context(self):
        foreign = tuple(replace(source, scope_refs=("tenant-a/project-b",)) for source in self.sources())
        candidate = self.proposal("redundant", sources=foreign)
        with self.assertRaisesRegex(ValueError, "consolidation.*scope"):
            plan_metabolism_maintenance((), context=self.context(), consolidation_proposals=(candidate,))

    def test_ineligible_judgment_is_not_bound_as_current_source_evidence(self):
        a, b = self.sources()
        candidate = self.proposal("redundant", sources=(a, replace(b, disputed=True)))
        plan = plan_metabolism_maintenance((), context=self.context(), consolidation_proposals=(candidate,))
        original = run_record(planned_operations=("index_rebuild",), constituent_decisions=(),
                              housekeeping_only=True, semantic_memory_changed=False)
        bound = bind_metabolism_plan(original, plan)
        self.assertEqual(bound["source_evidence_refs"], original["source_evidence_refs"])
        self.assertEqual(bound["planned_operations"], original["planned_operations"])
        self.assertEqual(bound["constituent_decisions"], [])

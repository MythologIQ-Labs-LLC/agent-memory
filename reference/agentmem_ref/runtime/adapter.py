"""The governed adapter.

Implements the end-to-end path the runtime-evidence program requires:

```text
evidence -> proposal -> authority envelope -> permitted action set
         -> selected action -> substrate mutation -> decision receipt
         -> retrieval candidate -> governed admission -> active context
```

Everything the mapped substrate cannot supply is supplied here: enforced scope
filtering, an authority gate in front of every write, lifecycle state,
tombstones, and receipts. The substrate stores; it never decides.

Stdlib only apart from the schema validation reached through `receipts`.
"""

from __future__ import annotations

import json

from typing import Callable, Mapping, Sequence

import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from ..core import policy, receipts
from ..core.evidence_qualification import EvidenceItem
from ..core.verification import VerifierRegistry
from ..core.readmission import RejectedValueRegistry
from ..state.substrate import DeterministicIds, Episode, Fact, TemporalGraphPort
from . import cross_fact_currentness as cross_fact
from . import proposition_semantics as semantics
from . import typed_proposition as typed
from .temporal_intent import DECLARED_TEMPORAL_KEY, declared_temporal, parse_time

#: #809 (F-R3-2): the canonical derivation of a governed write, recorded in the fact's
#: attributes apart from the caller-supplied ``episode_uuids``. Only a cited reference that
#: names a fact of this tenant the writer was eligible to read at commit time is bound; every
#: other reference (an external evidence identifier, an id nobody wrote, a fact outside the
#: writer's scope) is unknown, stays in ``episode_uuids`` as evidence, and carries no deletion
#: state. Deletion taint, residue and the public withholding read the bound set only.
DERIVATION_KEY = "canonical_derivation"
DERIVATION_POLICY = "writer-eligible-at-commit/1"
#: #809 legacy upgrade: the derivation record a pre-#809 fact receives, reconstructed from durable
#: state only (reports/validation/809-legacy-upgrade/decision.PREREGISTERED.md).
RECONSTRUCTED_POLICY = "writer-eligible-reconstructed/1"
LEGACY_UPGRADE_KEY = "canonical_derivation_upgrade"
LEGACY_CLASSES = ("eligible", "ineligible_scope", "unknown_reference", "forward_reference",
                  "membership_undecidable", "order_undecidable", "scope_undecidable")
LEGACY_UNDECIDABLE = frozenset(("membership_undecidable", "order_undecidable", "scope_undecidable"))


class Clock:
    """Deterministic clock, so runs are reproducible.

    Each tick is one second after ``2026-01-01T00:00:00Z``. Timestamps are valid
    ISO-8601 and sort chronologically as strings for every tick. Earlier revisions
    rendered the raw tick as the seconds field, so ticks >= 60 produced invalid
    timestamps and ticks >= 100 stopped sorting chronologically; see #538.
    """

    _EPOCH = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def __init__(self, start: int = 0, guard=None) -> None:
        self._t = start
        # #816: on a runtime-owned durable store the tick is published governance state, so the
        # owner may require a generation before it moves.
        self.guard = guard

    def now(self) -> str:
        if self.guard is not None:
            self.guard()
        self._t += 1
        return (self._EPOCH + timedelta(seconds=self._t)).strftime("%Y-%m-%dT%H:%M:%SZ")


class DeterministicSelector:
    """Prefers the requested operation when permitted, else the first permitted action."""

    mode = "deterministic"

    def select(self, permitted: tuple[str, ...], preferred: str | None) -> str:
        if not permitted:
            return receipts.NO_ACTION
        if preferred in permitted:
            return preferred
        return permitted[0]


class StochasticSelector:
    """Samples uniformly from the permitted set.

    Doctrine permits stochastic action selection *inside* an authority
    envelope. It is the adapter, not this selector, that guarantees the choice
    stays inside: a selector is untrusted by construction, so whatever it
    returns is re-checked against the permitted set before use.
    """

    mode = "stochastic"

    def __init__(self, seed: int) -> None:
        self._rng = random.Random(seed)

    def select(self, permitted: tuple[str, ...], preferred: str | None) -> str:
        if not permitted:
            return receipts.NO_ACTION
        return self._rng.choice(list(permitted))


@dataclass
class CommitResult:
    decision: policy.Decision
    pama_decision: dict
    receipt: dict
    events: list[dict] = field(default_factory=list)
    committed: bool = False
    fact_uuid: str | None = None
    refusal: str | None = None


# #549: current-state admission and historical-evidence admission are distinct modes.
CURRENT_STATE_ADMISSION = "current_state"
HISTORICAL_EVIDENCE_ADMISSION = "historical_evidence"
ERROR_CORRECTION = "error_correction"
STATE_CHANGE = "state_change"
REPLACEMENT_KINDS = (ERROR_CORRECTION, STATE_CHANGE)
REPLACEMENT_RECORDS_KEY = "replacement_records"


@dataclass
class AdmissionResult:
    candidates: list[str] = field(default_factory=list)
    admitted: list[str] = field(default_factory=list)
    refusals: dict[str, str] = field(default_factory=dict)
    # GAP-SEC-02 (LD5): additive record fields. Defaulted so the 70 existing
    # governed_recall call sites, which read only candidates/admitted/refusals,
    # are unaffected. Schema-backing this class is GAP-ARCH-01 / Sprint 4; this
    # cycle must not freeze a contract that boundary freeze will re-shape.
    decisions: dict[str, dict] = field(default_factory=dict)
    policy_version: str = ""
    evaluated_at: str = ""
    # #548: how raw discovery matches became candidates. Never a count.
    candidate_policy: dict = field(default_factory=dict)
    # #549: per-admitted-candidate admission basis (mode, and for historical evidence the
    # replacement kind and validity it was admitted under).
    admission_basis: dict[str, dict] = field(default_factory=dict)
    admission_mode: str = CURRENT_STATE_ADMISSION


# #548 (#522 Part B): raw discovery matches that fail the shared domain-eligibility
# predicate never become candidates. The predicate uses only necessary conditions that
# full canonical admission rechecks on every candidate; it is a minimisation boundary,
# never permission.
PREFILTER_POLICY_ID = "domain-eligibility-prefilter"
PREFILTER_POLICY_VERSION = "1.0.0"
CANDIDATE_SCOPE = "domain_eligible"


def candidate_policy_evidence() -> dict:
    """Per-recall proof of how candidates were formed. Carries no identifiers and no counts."""

    return {
        "candidate_scope": CANDIDATE_SCOPE,
        "prefilter_policy_id": PREFILTER_POLICY_ID,
        "prefilter_policy_version": PREFILTER_POLICY_VERSION,
        "prefilter_authority": "none",
        "admission": "full_canonical_admission_on_every_candidate",
    }


def eligible_search(substrate, query: str, tenant: str, eligible, eligible_identity=None) -> list:
    """Tenant-partitioned lexical discovery restricted to domain-eligible facts.

    Reference substrates accept ``eligible`` and skip ineligible facts before scoring.
    Any other substrate is searched as before and filtered afterwards, which removes
    visibility but not the scoring work.

    #591: a substrate that declares ``supports_identity_prefilter`` also receives
    ``eligible_identity(uuid, group_id)``, the same domain-eligibility predicate
    evaluated on a fact's identity. It can then skip materializing facts that cannot
    become candidates. It still applies ``eligible(fact)`` to every fact it
    materializes, so candidate membership and order are unchanged. Both predicates
    are minimization only, never permission.
    """

    if eligible_identity is not None and getattr(substrate, "supports_identity_prefilter", False):
        return list(substrate.search(query, group_ids=[tenant], eligible=eligible, eligible_identity=eligible_identity))
    try:
        return list(substrate.search(query, group_ids=[tenant], eligible=eligible))
    except TypeError:
        return [(fact, score) for fact, score in substrate.search(query, group_ids=[tenant]) if eligible(fact)]


#: #786: one refusal for every governed write whose target has a live head outside the
#: writer's scope. It names neither the reason nor the memory, and is never "stale" or
#: "rejected", so the refused writer learns nothing about the protected memory's state.
WRITE_TARGET_REFUSAL = "target_unavailable"
#: authority ref the authorize event of a write-target-refused proposal carries
WRITE_TARGET_REFUSED_REF = "write-target:refused"

# #786 (security lineage, opt-in, pending durable SQLite qualification): creator-principal
# ownership of a logical memory lineage. The owner is recorded in canonical scope metadata only
# when the host asks for it, is inherited by every later version and generation, and is enforced
# inside the canonical write and delete gates. Only the owner may replace a head or re-create a
# deleted owned id; the owner or an explicitly delegated principal may revoke it. Refusals use
# the contract's write-target token, so ownership adds no refusal vocabulary.
OWNERSHIP_CREATOR_PRINCIPAL = "creator_principal_v1"
OWNER_SCOPE_KEY = "owner_principal_ref"
REVOCATION_DELEGATIONS_KEY = "revocation_delegation_authority"
REVOCATION_OPERATIONS = frozenset({"pruning", "permanent_deletion"})


@dataclass(frozen=True)
class RecallContext:
    """Authority context for one governed recall request.

    Domain refs are logical authority boundaries. They are not storage
    partitions and their tuple order does not imply hierarchy. A target context
    may carry several active domains so mandatory compartment constraints can
    be checked conjunctively without redefining ordinary domain routes.
    """

    target_domain_refs: tuple[str, ...]
    principal_ref: str = ""
    project_ref: str = ""
    task_ref: str = ""
    purpose: str = ""


class GovernedMemoryAdapter:
    """Wraps a permissive substrate in the governance it does not provide."""

    def __init__(
        self,
        substrate: TemporalGraphPort,
        tenant: str,
        clock: Clock | None = None,
        selector=None,
        verifier_registry: "VerifierRegistry | None" = None,
    ) -> None:
        # ADR-037 step 4b-2. Verifier trust is configured HERE, by the host that
        # builds the adapter -- not passed per operation by whoever is making a
        # proposal. Registering your own verifier is certifying your own
        # evidence. An empty registry is the safe default: evidence naming a
        # verifier nobody holds stays `asserted`, exactly as step 2 defined.
        self._verifier_registry = verifier_registry or VerifierRegistry()
        self._substrate = substrate
        self._tenant = tenant
        self._clock = clock or Clock()
        self._selector = selector or DeterministicSelector()
        # GAP-SEC-08 (LD1): draw identifiers from the substrate when it offers
        # a counter, so adapters sharing a substrate cannot mint colliding ids.
        # Attribute discovery, not a Protocol member: TemporalGraphPort is a
        # Protocol and declaring next_id would break external implementations.
        # Single-adapter sequences are unchanged -- a substrate counter starting
        # at zero with one consumer emits exactly what the per-adapter counter
        # emitted before.
        substrate_ids = getattr(substrate, "_ids", None)
        self._ids = substrate_ids if isinstance(substrate_ids, DeterministicIds) else DeterministicIds("ref")
        self.containment_violations: list[str] = []
        self._state_version: dict[str, int] = {}
        self._disputed: set[str] = set()
        self._tombstones: dict[str, dict] = {}
        self._fact_scope: dict[str, dict] = {}
        # GAP-SEC-03 (LD2): fact -> the memory it was written for. _fact_scope
        # carries no memory reference and _current_fact_by_memory holds only the
        # *current* fact per memory, so neither can authorize deleting a
        # superseded fact. Snapshotted by restart_runtime (LD2b).
        self._fact_memory: dict[str, str] = {}
        self._shared_domain_members: dict[str, set[str]] = {}
        self._current_fact_by_memory: dict[str, str] = {}
        self._rejected_values = RejectedValueRegistry()
        self.events: list[dict] = []
        # Sprint 4c-2 (ADR-038): adapter-owned ledger state for layers above this one
        # (the memory-layer action path keeps its consumption records here). Persisted
        # by restart_runtime beside `events`; JSON-able; not a host interface.
        self.extension_state: dict[str, dict] = {}
        # #550: derived, rebuildable index (proposition slot, scope) -> fact uuids. Built lazily from
        # the persisted write-semantics attributes; every hit is re-validated before use.
        self._semantic_slot_index: dict[str, dict[str, dict]] | None = None

    # -- isolation-domain administration -------------------------------

    def set_shared_domain_members(self, domain_ref: str, members: tuple[str, ...]) -> None:
        """Replace current membership for a governed shared-memory domain.

        This is a narrow reference seam, not a complete membership service.
        Recall always consults the current set so revocation affects subsequent
        admission without rewriting the retained memory itself.
        """
        if not domain_ref:
            raise ValueError("shared domain requires a stable domain ref")
        self._shared_domain_members[domain_ref] = set(members)

    # -- write path -----------------------------------------------------

    def evaluate_proposal(
        self,
        proposal: policy.Proposal,
        *,
        evidence: "Sequence[EvidenceItem] | None" = None,
        attestation: policy.ExternalVerification | None = None,
    ) -> policy.Decision:
        """Evaluate without writing, through this adapter's own verifier registry.

        Sprint 4a (LD5): the public ``approve`` stage. Qualified evidence (with
        an optional attestation) uses the evidence path; an attestation alone
        uses external verification; otherwise the base evaluation runs. The
        governed commit and delete paths use the same selection.
        """
        if evidence:
            from ..core.evidence_qualification import group_by_dependence

            return policy.evaluate_with_qualified_evidence(
                proposal,
                group_by_dependence(evidence, verifiers=self._verifier_registry.as_mapping()),
                attestation=attestation,
            )
        if attestation is not None:
            return policy.evaluate_with_external_verification(proposal, attestation)
        return policy.evaluate(proposal)

    # -- #786 write-target authority -------------------------------------

    def writer_context(self, *, isolation_domain_refs=(), scope: str = "", actor_id: str = "",
                       project_ref: str = "", task_ref: str = "", purpose: str = "") -> RecallContext:
        """The authority context a governed write carries: the same five fields recall binds.

        Derived exactly as ``_write_scope`` derives the scope a new fact is stored under, so a
        writer is held to the eligibility its own writes would carry. Public so a facade can
        resolve its state snapshot under the same context the adapter will judge.
        """
        domain_refs = tuple(isolation_domain_refs) or ((scope,) if scope else (self._tenant,))
        return RecallContext(target_domain_refs=domain_refs, principal_ref=actor_id,
                             project_ref=project_ref, task_ref=task_ref, purpose=purpose)

    def _writer_context(self, proposal: policy.Proposal) -> RecallContext:
        return self.writer_context(
            isolation_domain_refs=proposal.isolation_domain_refs, scope=proposal.scope,
            actor_id=proposal.actor_id, project_ref=proposal.project_ref, task_ref=proposal.task_ref,
            purpose=proposal.purpose)

    def fact_eligible_for_writer(self, fact_uuid: str, proposal: policy.Proposal) -> bool:
        """#786: may this proposal's writer act on ``fact_uuid``? The same tenant, isolation
        domain, shared-membership, project and task gates recall applies (``_domain_identity_refusal``).
        A fact without recorded scope is ineligible (fail closed, as on read)."""
        return self.fact_eligible_in_context(fact_uuid, self._writer_context(proposal))

    def fact_eligible_in_context(self, fact_uuid: str, context: RecallContext) -> bool:
        fact = self._substrate.get_fact(fact_uuid)
        group_id = fact.group_id if fact is not None else self._tenant
        return self._domain_identity_refusal(fact_uuid, group_id, context) is None

    def _scope_continuity_refusal(self, head: str, proposal: policy.Proposal) -> str | None:
        """#786 (review F2): a write that replaces a live head must leave the memory readable
        by the scope that holds it. The head's own scope, read as a context (with the writer's
        principal, so shared membership is still the writer's), must be eligible for the scope
        the new fact would be stored under; otherwise the write would move the memory out of
        its holders' reach (an orphaned head nobody can read, or a private capture of a shared
        one). Deletion and dispute store no new scope and need no continuity check."""
        current = self._fact_scope.get(head)
        if current is None:
            return "unknown_scope"
        holder = RecallContext(
            target_domain_refs=tuple(current.get("domain_refs", ())),
            principal_ref=proposal.actor_id,
            project_ref=str(current.get("project_ref") or ""),
            task_ref=str(current.get("task_ref") or ""),
            purpose=str(current.get("purpose") or ""),
        )
        domain_refs = tuple(proposal.isolation_domain_refs) or (
            (proposal.scope,) if proposal.scope else (self._tenant,))
        new_scope = {
            "domain_refs": domain_refs,
            "required_domain_refs": tuple(dict.fromkeys(proposal.required_isolation_domain_refs)),
            "project_ref": proposal.project_ref,
            "task_ref": proposal.task_ref,
        }
        refusal = self._scope_refusal(new_scope, holder)
        if refusal is not None:
            return refusal
        # no widening either (second review F-F): a supersession may not open a route the
        # holders did not admit (a new domain, a dropped required domain, a cleared project or
        # task), or a shared memory would escape its membership gate
        old_domains, new_domains = set(current.get("domain_refs", ())), set(domain_refs)
        old_required, new_required = set(current.get("required_domain_refs", ())), set(new_scope["required_domain_refs"])
        if not new_domains <= old_domains or not old_required <= new_required:
            return "scope_widened"
        for key in ("project_ref", "task_ref"):
            if current.get(key) and not new_scope[key]:
                return "scope_widened"
        # and no narrowing (third review F-R3-1): the holder context above admits the writer
        # through any one of the head's routes, so a single-route holder could otherwise store a
        # head the other holders cannot read (a dropped domain, an added required domain or a
        # project/task they do not carry) and occupy the id. A supersession keeps the head's
        # scope exactly; re-scoping a shared memory is a governed act of its own, not a write.
        if not old_domains <= new_domains or not new_required <= old_required:
            return "scope_narrowed"
        for key in ("project_ref", "task_ref"):
            if (new_scope[key] or "") != (current.get(key) or ""):
                return "scope_narrowed"
        return None

    def write_target_refusal(self, proposal: policy.Proposal) -> str | None:
        """#786: a write that targets a logical memory with a live current fact must be
        authorized for that fact's canonical scope, and must keep the memory within reach of
        the scope that holds it.

        No live head (never written, or governed-deleted) means the id is open: creation and
        the #776 re-creation of a deleted id as a fresh generation are unchanged. A live head
        outside the writer's scope refuses -- ``WRITE_TARGET_REFUSAL`` for a promotion, else the
        same ``fact_not_found`` deletion and dispute report, naming neither the reason nor the
        memory it protected -- before staleness,
        readmission or the rejected-value registry are consulted, so nothing about the
        protected memory reaches the refused writer.
        """
        head = self._current_fact_by_memory.get(proposal.target_reference)
        if head is None:
            # #786 ownership: a deleted owned id is re-created only by a principal that owned it.
            owners = self._deleted_generation_owners(proposal)
            if owners and proposal.actor_id not in owners:
                return WRITE_TARGET_REFUSAL
            return None
        if self.fact_eligible_for_writer(head, proposal) and self._scope_continuity_refusal(head, proposal) is None:
            # #786 ownership: an owned lineage's head is replaced only by its owner.
            if self._owner_refusal(proposal, head) is not None:
                return WRITE_TARGET_REFUSAL
            return None
        # an operation that presupposes an existing fact (correction, ...) reads as "no such
        # fact", exactly as governed deletion and dispute do; a promotion onto a protected id
        # cannot claim absence, so it reports only that the id is unavailable to this writer
        return WRITE_TARGET_REFUSAL if proposal.operation == "promotion" else "fact_not_found"

    def _lineage_owner(self, proposal: policy.Proposal, ownership: str | None) -> str | None:
        """The owner a new head carries: inherited from the live head or a deleted owned
        generation, or the creator when the host asks. An unowned lineage is never claimed by
        a later version: ownership is established only by the write that creates it."""
        current_uuid = self._current_fact_by_memory.get(proposal.target_reference)
        if current_uuid is not None:
            return (self._fact_scope.get(current_uuid) or {}).get(OWNER_SCOPE_KEY)
        owners = self._deleted_generation_owners(proposal)
        if owners:
            return proposal.actor_id  # write_target_refusal admitted only a prior owner
        if ownership == OWNERSHIP_CREATOR_PRINCIPAL:
            if not proposal.actor_id:
                raise ValueError("creator-principal ownership requires a proposing principal")
            return proposal.actor_id
        return None

    def _deleted_generation_owners(self, proposal: policy.Proposal) -> frozenset[str]:
        """Owners of the deleted generations of ``proposal``'s target that its writer is scope-eligible for.

        #786 review RF2: a deleted generation outside the writer's scope is not consulted, so a
        deleted owned id reads to another scope exactly as a never-written id (#777: a deleted
        lineage is withheld), and that scope's re-creation is its own unowned generation."""
        if not self._tombstones:
            return frozenset()
        return frozenset(
            owner for uuid, bound in self._fact_memory.items()
            if bound == proposal.target_reference and uuid in self._tombstones
            and (owner := (self._fact_scope.get(uuid) or {}).get(OWNER_SCOPE_KEY))
            and self.fact_eligible_for_writer(uuid, proposal)
        )

    def lineage_owner(self, memory_id: str) -> str | None:
        """The recorded owner of a logical memory's current head, if it is owned."""
        current_uuid = self._current_fact_by_memory.get(memory_id)
        if current_uuid is None:
            return None
        return (self._fact_scope.get(current_uuid) or {}).get(OWNER_SCOPE_KEY)

    def revocation_delegates(self, memory_id: str) -> tuple[str, ...]:
        state = self.extension_state.get(REVOCATION_DELEGATIONS_KEY) or {}
        return tuple((state.get("delegates") or {}).get(memory_id, ()))

    def _owner_refusal(self, proposal: policy.Proposal, fact_uuid: str) -> str | None:
        owner = (self._fact_scope.get(fact_uuid) or {}).get(OWNER_SCOPE_KEY)
        if owner is None or proposal.actor_id == owner:
            return None
        bound_memory = self._fact_memory.get(fact_uuid, proposal.target_reference)
        if proposal.operation in REVOCATION_OPERATIONS and proposal.actor_id in self.revocation_delegates(bound_memory):
            return None
        return "owner_required"

    def canonical_project_refs(self) -> frozenset[str]:
        """Projects named by canonical scope metadata, including retained tombstones (#786).

        Host-side store identity checks (store-open contract) use this to keep a pre-profile
        legacy store bound to the single project it already contains. It grants nothing.
        """
        return frozenset(scope["project_ref"] for scope in self._fact_scope.values() if scope.get("project_ref"))

    def commit_proposal(
        self,
        proposal: policy.Proposal,
        fact_text: str,
        episode: Episode | None = None,
        *,
        evidence: "Sequence[EvidenceItem] | None" = None,
        attestation: policy.ExternalVerification | None = None,
        temporal: "Mapping[str, str] | None" = None,
        replacement_kind: str = ERROR_CORRECTION,
        source_ref: str | None = None,
        typed_write: "Mapping[str, object] | None" = None,
        ownership: str | None = None,
    ) -> CommitResult:
        """Commit a proposal through the governed path.

        SCOPE ADDITION, disclosed (ADR-037 step 4b-2, entry #24). The flip
        removed the asserted discharge for `require_review`, and this adapter --
        the primary governed entry point -- had **no** way to present evidence:
        it called `policy.evaluate` directly. Every adapter caller would have
        been left with a refusal and no reachable remediation, which is the halt
        ADR-037's sequencing principle forbids.

        `evidence` is optional and defaults to None, so a caller that supplies
        none behaves exactly as before unless it supplies an `attestation` for
        an existing external-verification authority path. Supplying evidence
        routes through `policy.evaluate_with_qualified_evidence`, which enforces
        R5's ladder. Supplying only an attestation routes through
        `policy.evaluate_with_external_verification`; that evaluator changes
        only `require_external_verification` outcomes and leaves ordinary
        `require_review` parked.

        **There is deliberately no `verifiers=` parameter.** Verifier trust is
        held by this adapter's `verifier_registry`, configured by the host that
        constructs it. A per-call mapping would let a caller register its own
        verifier, which is certifying its own evidence -- `review_satisfied=True`
        rebuilt with more Python (operator ruling, 2026-09-05).

        Evidence never touches `review_satisfied` or `approval_refs`. Those are
        legacy migration state; qualified discharge is its own path.

        Mirrors Loop 7's disclosed addition of `external_verification` to
        `governed_delete` for the same reason: capping a discharge without
        providing the replacement channel removes a legitimate operation rather
        than governing it.

        `typed_write` (#732 R1/R2) carries a validated caller-declared typed
        proposition or a persisted extraction record. It is write-time evidence
        only and grants nothing; PAMA decides exactly as without it.
        """
        if ownership not in (None, OWNERSHIP_CREATOR_PRINCIPAL):
            raise ValueError(f"unsupported ownership mode {ownership!r}")
        correlation = self._ids.next()
        # #786: the target's live head decides whether this writer may act on it at all. The
        # optional episode is retained only by a committed write (below); a refused proposal
        # leaves no episodic content behind.
        target_refusal = self.write_target_refusal(proposal)
        propose_event = self._event("memory.propose", proposal.target_reference, correlation)

        if evidence:
            from ..core.evidence_qualification import group_by_dependence

            decision = policy.evaluate_with_qualified_evidence(
                proposal,
                group_by_dependence(
                    evidence, verifiers=self._verifier_registry.as_mapping()
                ),
                attestation=attestation,
            )
        elif attestation is not None:
            decision = policy.evaluate_with_external_verification(proposal, attestation)
        else:
            decision = policy.evaluate(proposal)
        authority = {
            "permitted_actions": list(decision.permitted_actions),
            "prohibited_actions": list(decision.prohibited_actions),
            "selection_mode": "none",
        }
        if target_refusal is not None:
            # the audit record names the write-target refusal; the public history projection
            # withholds the whole correlation from the memory's readers (review F7)
            authority["authority_refs"] = [WRITE_TARGET_REFUSED_REF]
        authorize_event = self._event(
            "memory.authorize",
            proposal.target_reference,
            correlation,
            causation_id=propose_event["event_id"],
            policy_version=decision.policy_version,
            authority=authority,
        )
        events = [propose_event, authorize_event]

        if target_refusal is not None:
            # the protected memory's version, staleness and rejected values are not this
            # writer's to learn: the write is blocked exactly as a stale one is
            stale, readmission_blocked = False, False
            selected = self._select_action(decision, proposal, blocked_by_stale=True)
            commits = False
            before_state = "v0"
        else:
            stale = self._is_stale(proposal)
            readmission_blocked = self._readmission_blocked(proposal, fact_text, attestation)
            selected = self._select_action(
                decision,
                proposal,
                blocked_by_stale=stale or readmission_blocked,
            )
            commits = selected == proposal.operation
            before_state = f"v{self.public_state_version(proposal.target_reference)}"

        if readmission_blocked:
            events.append(
                self._event(
                    "memory.readmission_blocked",
                    proposal.target_reference,
                    correlation,
                    causation_id=authorize_event["event_id"],
                    policy_version=decision.policy_version,
                )
            )

        fact_uuid = None
        if commits:
            owner = self._lineage_owner(proposal, ownership)
            if episode is not None:
                self._substrate.add_episode(episode)
            if proposal.operation == "correction":
                self._supersede_current(proposal, replacement_kind, temporal)
                self._rejected_values.readmit(
                    memory_id=proposal.target_reference,
                    value=fact_text,
                    proposal_id=proposal.proposal_id,
                    readmitted_at=self._clock.now(),
                    verifier_principal_id=(
                        attestation.verifier_principal_id if attestation is not None else None
                    ),
                    authority_kind=(
                        attestation.authority_kind if attestation is not None else None
                    ),
                )
            fact_uuid = self._write(proposal, fact_text, temporal, source_ref=source_ref, typed_write=typed_write,
                                    owner=owner)
            self._current_fact_by_memory[proposal.target_reference] = fact_uuid
            events.append(
                self._event(
                    "memory.commit",
                    proposal.target_reference,
                    correlation,
                    causation_id=authorize_event["event_id"],
                    policy_version=decision.policy_version,
                )
            )
        after_state = "v0" if target_refusal is not None else f"v{self.public_state_version(proposal.target_reference)}"

        receipt_id = self._ids.next()
        receipt = receipts.build_receipt(
            receipt_id=receipt_id,
            proposal=proposal,
            decision=decision,
            selected_action=selected,
            selection_mode=self._selector.mode if selected != receipts.NO_ACTION else "none",
            timestamp=self._clock.now(),
            before_state=before_state,
            after_state=after_state,
            rollback_ref=f"recovery:{proposal.target_reference}:{before_state}" if commits else None,
        )
        pama_decision = receipts.build_pama_decision(
            proposal,
            decision,
            selected,
            self._selector.mode if selected != receipts.NO_ACTION else None,
            receipt_id,
        )
        events.append(
            self._event(
                "memory.receipt",
                proposal.target_reference,
                correlation,
                causation_id=events[-1]["event_id"],
                receipt_ref=receipt_id,
            )
        )
        self.events.extend(events)

        refusal = target_refusal
        if refusal is None and stale:
            refusal = "stale_authorization"
        elif refusal is None and readmission_blocked:
            refusal = "rejected_value_requires_reconciliation"

        return CommitResult(
            decision=decision,
            pama_decision=pama_decision,
            receipt=receipt,
            events=events,
            committed=commits,
            fact_uuid=fact_uuid,
            refusal=refusal,
        )

    def _is_stale(self, proposal: policy.Proposal) -> bool:
        """Authority binds to the state it was resolved against (the generation-relative
        public version: a governed head deletion retires the counter, so a no-head id is
        ``v0`` to every writer and no former count can be probed through a snapshot)."""
        if not proposal.state_snapshot:
            return False
        return proposal.state_snapshot != f"v{self.visible_state_version(proposal)}"

    def visible_state_version(self, proposal: policy.Proposal) -> int:
        """The public version as this writer may see it: a memory whose live head the writer
        may not act on reads ``0`` to that writer (the same ``v0`` its facade snapshot
        resolves), so neither a staleness verdict nor a receipt on the writer's own deleted
        generation can disclose that another scope holds a live generation (#786 v2 replay)."""
        head = self._current_fact_by_memory.get(proposal.target_reference)
        if head is not None and not self.fact_eligible_for_writer(head, proposal):
            return 0
        return self.public_state_version(proposal.target_reference)

    def _readmission_blocked(
        self,
        proposal: policy.Proposal,
        fact_text: str,
        attestation: policy.ExternalVerification | None,
    ) -> bool:
        """Fail closed when an exact rejected value attempts silent re-entry.

        ADR-027 requires an explicit governed reversal rather than a caller-set
        approval flag. Qualified evidence may authorize the correction through
        PAMA, but re-admission additionally requires a proposal-bound external
        attestation. The two inputs remain separate: evidence supports the
        proposition; the attestation supplies reversal authority.
        """
        record = self._rejected_values.active(proposal.target_reference, fact_text)
        if record is None:
            return False
        # #786 (review F1): a rejection belongs to the generation whose fact it superseded. A
        # deleted generation's rejections neither block a fresh generation of the id nor
        # disclose themselves to it through the refusal.
        if self._current_fact_by_memory.get(proposal.target_reference) is None or self.memory_deleted(
                record.superseded_fact_uuid):
            return False
        approved_reversal = (
            proposal.operation == "correction"
            and attestation is not None
            and policy.attestation_refusal(proposal, attestation) is None
        )
        return not approved_reversal

    def _supersede_current(
        self,
        proposal: policy.Proposal,
        replacement_kind: str = ERROR_CORRECTION,
        temporal: "Mapping[str, str] | None" = None,
    ) -> None:
        """Invalidate the current fact; record why it was replaced.

        ``error_correction`` (default): the prior value was wrong. It is recorded as a
        rejected value and is never presented as historically true.

        ``state_change`` (#549): the prior value was true until the replacement's
        effective time. It is not a rejected value. It becomes eligible only for explicit
        historical or as-of recall at a time inside its validity, and only as non-current
        historical evidence. The kind is part of the governed correction proposal
        (same PAMA decision), is recorded, and is inspectable.

        This is the minimum correction seam needed to test ADR-023/ADR-027
        composition. It does not claim full #142 closure.
        """
        if replacement_kind not in REPLACEMENT_KINDS:
            raise ValueError(f"unknown replacement kind {replacement_kind!r}")
        current_uuid = self._current_fact_by_memory.get(proposal.target_reference)
        if not current_uuid:
            return
        current = self._substrate.get_fact(current_uuid)
        if current is None or current.is_event_invalid:
            return

        rejected_at = self._clock.now()
        self._record_replacement(current, proposal, replacement_kind, temporal, rejected_at)
        if replacement_kind == STATE_CHANGE:
            self._substrate.invalidate_fact(current.uuid, invalid_at=rejected_at, expired_at=self._clock.now())
            return
        self._rejected_values.reject(
            memory_id=proposal.target_reference,
            value=current.fact_text,
            superseded_fact_uuid=current.uuid,
            correction_proposal_id=proposal.proposal_id,
            evidence_refs=tuple(proposal.evidence_refs),
            scope=proposal.scope,
            rejected_at=rejected_at,
        )
        self._substrate.invalidate_fact(
            current.uuid,
            invalid_at=rejected_at,
            expired_at=self._clock.now(),
        )

    def _select_action(self, decision: policy.Decision, proposal: policy.Proposal, blocked_by_stale: bool) -> str:
        permitted = decision.permitted_actions
        if not permitted:
            return receipts.NO_ACTION
        if blocked_by_stale:
            return "defer" if "defer" in permitted else permitted[0]

        choice = self._selector.select(permitted, proposal.operation)
        return self._contain(permitted, choice)

    def _contain(self, permitted: tuple[str, ...], choice: str) -> str:
        """Re-check any selector's output against the envelope.

        A selector is untrusted: deterministic, stochastic, or learned, it
        proposes and does not authorize. A choice outside the permitted set is
        a containment violation, recorded and failed closed to a deferral
        rather than executed. Randomness does not create permission.
        """
        try:
            receipts.enforce_selection(permitted, choice)
        except ValueError as exc:
            self.containment_violations.append(str(exc))
            return "defer" if "defer" in permitted else permitted[0]
        return choice

    def _write(
        self,
        proposal: policy.Proposal,
        fact_text: str,
        temporal: "Mapping[str, str] | None" = None,
        *,
        source_ref: str | None = None,
        typed_write: "Mapping[str, object] | None" = None,
        owner: str | None = None,
    ) -> str:
        declared = declared_temporal(temporal)
        scope = self._write_scope(proposal)
        if owner is not None:
            scope = {**scope, OWNER_SCOPE_KEY: owner}
        uuid = self._ids.next()
        attributes: dict = {DECLARED_TEMPORAL_KEY: declared} if declared else {}
        # #671 C1: immutable write provenance (actor, adapter tenant, purpose, channel, source_ref);
        # derived here from the governed proposal, never from caller overrides.
        attributes[cross_fact.WRITE_PROVENANCE_KEY] = cross_fact.write_provenance(
            actor_id=proposal.actor_id,
            tenant=self._tenant,
            purpose=proposal.purpose,
            operation=proposal.operation,
            source_ref=cross_fact.validate_source_ref(source_ref),
        )
        attributes[semantics.WRITE_SEMANTICS_KEY] = semantics.persisted_form(
            self._interpret_write(uuid, proposal.target_reference, fact_text, declared, scope, typed_write)
        )
        # #809: the canonical derivation is decided here, once, under the writer's own authority
        attributes[DERIVATION_KEY] = {"policy": DERIVATION_POLICY, "bound": list(self._bound_derivation(proposal))}
        self._substrate.write_fact(
            Fact(
                uuid=uuid,
                fact_text=fact_text,
                group_id=self._tenant,
                episode_uuids=tuple(proposal.evidence_refs),
                valid_at=self._clock.now(),
                created_at=self._clock.now(),
                attributes=attributes,
            )
        )
        self._fact_scope[uuid] = scope
        summary = semantics.index_summary(attributes[semantics.WRITE_SEMANTICS_KEY])
        if summary is not None and self._semantic_slot_index is not None:
            key = self._semantic_key(semantics.write_slot(summary), scope)
            self._semantic_slot_index.setdefault(key, {})[uuid] = summary
        typed_summary = self._typed_summary(attributes[semantics.WRITE_SEMANTICS_KEY])
        if typed_summary is not None and self._semantic_slot_index is not None:
            key = self._semantic_key(typed_summary["typed_proposition"]["slot"], scope)
            self._semantic_slot_index.setdefault(key, {})[uuid] = typed_summary
        self._fact_memory[uuid] = proposal.target_reference
        self._state_version[proposal.target_reference] = self._state_version.get(proposal.target_reference, 0) + 1
        return uuid

    # -- canonical derivation (#809, F-R3-2) --------------------------------

    def _bound_derivation(self, proposal: policy.Proposal) -> tuple[str, ...]:
        """The cited references that become canonical derivation links of this write.

        A reference binds iff it names a fact this adapter governed (its canonical scope is
        recorded in ``_fact_scope``, which survives pruning and permanent deletion, so a purged
        source still binds) and the writer is eligible for that fact under the #786 writer
        gates (tenant, isolation domains, shared membership, project, task; the scope gates
        only, never lifecycle: a deleted source the writer could read binds, so deletion
        completeness holds). Evaluated at commit and persisted: a later change of membership
        or scope neither unbinds a legitimate dependency nor binds one retroactively, and a
        reference that names no fact yet never binds later (fail closed). Every other
        reference is unknown: it is kept verbatim in ``episode_uuids`` as caller-supplied
        evidence and is never a dependency, so citing an id outside the writer's scope commits,
        reads and is withheld exactly like citing an id nobody wrote.
        """
        context = self._writer_context(proposal)
        bound: list[str] = []
        for ref in dict.fromkeys(ref for ref in proposal.evidence_refs if isinstance(ref, str)):
            if ref not in self._fact_scope:
                continue
            if self._domain_identity_refusal(ref, self._tenant, context) is None:
                bound.append(ref)
        return tuple(bound)

    # -- #809 legacy upgrade (reports/validation/809-legacy-upgrade/decision.PREREGISTERED.md) --

    def _legacy_facts(self) -> list[Fact]:
        return [fact for fact in getattr(self._substrate, "all_facts", tuple)()
                if DERIVATION_KEY not in (fact.attributes or {})]

    @staticmethod
    def _id_sequence(ref: str) -> int | None:
        head, _, tail = str(ref).rpartition("-")
        return int(tail) if head and tail.isdigit() else None

    def _governance_witness(self, ref: str) -> bool:
        """Whether this store ever governed ``ref`` as a fact: a scope record, a fact row, a
        memory binding or a tombstone naming it."""
        if ref in self._fact_scope or ref in self._fact_memory or ref in self._tombstones:
            return True
        if self._substrate.get_fact(ref) is not None:
            return True
        return any(ref in (record.get("deleted_fact_uuids") or ()) for record in self._tombstones.values())

    def _classify_legacy_reference(self, fact: Fact, ref: str) -> str:
        """One class per cited reference of a legacy fact, decided from durable state only:
        scope records (which survive purge), write provenance, id order, and the current
        shared-domain keys (never removed by the runtime). Write-time shared membership is not
        recorded and is never assumed."""
        if not isinstance(ref, str) or not self._governance_witness(ref):
            return "unknown_reference"
        scope_f = self._fact_scope.get(fact.uuid)
        scope_r = self._fact_scope.get(ref)
        if scope_f is None or scope_r is None:
            return "scope_undecidable"
        own, cited = self._id_sequence(fact.uuid), self._id_sequence(ref)
        if own is None or cited is None:
            return "order_undecidable"
        if cited >= own:  # minted after F, or F itself: never a prior dependency (#809 amendment 1)
            return "forward_reference"
        memory_domains, target_domains = set(scope_r["domain_refs"]), set(scope_f["domain_refs"])
        matching = memory_domains & target_domains
        if not matching or not set(scope_r.get("required_domain_refs", ())) <= target_domains:
            return "ineligible_scope"
        if scope_r.get("project_ref") and scope_r["project_ref"] != scope_f.get("project_ref", ""):
            return "ineligible_scope"
        if scope_r.get("task_ref") and scope_r["task_ref"] != scope_f.get("task_ref", ""):
            return "ineligible_scope"
        if matching <= set(self._shared_domain_members):
            return "membership_undecidable"
        return "eligible"

    def legacy_upgrade_status(self) -> dict:
        """``fresh`` (no legacy fact, no record), ``legacy_pending`` (legacy facts, no record),
        or the recorded status of the last upgrade (``legacy_qualified`` / ``legacy_unqualified``)."""
        record = self.extension_state.get(LEGACY_UPGRADE_KEY)
        legacy = len(self._legacy_facts())
        if record is not None:
            return {"status": record["status"], "legacy_facts": legacy, "record": dict(record)}
        return {"status": "legacy_pending" if legacy else "fresh", "legacy_facts": legacy, "record": None}

    def upgrade_canonical_derivation(self) -> dict:
        """Give every legacy fact a reconstructed derivation record (policy
        ``writer-eligible-reconstructed/1``: ``bound`` = eligible and undecidable references,
        ``classification`` per reference); ``episode_uuids`` and every other attribute stay
        verbatim; scope records are never created or altered. Undecidable edges are kept bound
        and quarantined; a store with any of them reads ``legacy_unqualified``. Idempotent: a
        later run rewrites nothing and returns the store record. Must run inside the durable
        runtime's transactional seam so the rewrites publish as one generation."""
        self._ids.ensure_allocatable()  # #816: outside that seam, refuse before anything moves
        rewrite = getattr(self._substrate, "rewrite_fact_attributes", None)
        legacy = self._legacy_facts()
        existing = self.extension_state.get(LEGACY_UPGRADE_KEY)
        if existing is not None and not legacy:
            record = dict(existing)
            record["runs"] = int(record.get("runs", 1)) + 1
            record["facts_rewritten"] = 0
            self.extension_state[LEGACY_UPGRADE_KEY] = record
            return dict(record)
        if legacy and rewrite is None:
            raise RuntimeError("substrate does not support the #809 legacy upgrade (no rewrite_fact_attributes)")
        edges = {name: 0 for name in LEGACY_CLASSES}
        quarantined: dict[str, list[str]] = {}
        for fact in legacy:
            classification = {ref: self._classify_legacy_reference(fact, ref) for ref in dict.fromkeys(fact.episode_uuids)}
            bound = [ref for ref, cls in classification.items() if cls == "eligible" or cls in LEGACY_UNDECIDABLE]
            held = [ref for ref, cls in classification.items() if cls in LEGACY_UNDECIDABLE]
            for cls in classification.values():
                edges[cls] += 1
            if held:
                quarantined[fact.uuid] = held
            attributes = dict(fact.attributes or {})
            attributes[DERIVATION_KEY] = {"policy": RECONSTRUCTED_POLICY, "bound": bound, "classification": classification}
            rewrite(fact.uuid, attributes)
        total = len(tuple(getattr(self._substrate, "all_facts", tuple)()))
        if existing is not None:
            edges = {k: edges[k] + int(existing.get("edges", {}).get(k, 0)) for k in LEGACY_CLASSES}
            quarantined = {**{k: list(v) for k, v in existing.get("quarantined", {}).items()}, **quarantined}
        record = {
            "policy": RECONSTRUCTED_POLICY,
            "status": "fresh" if not legacy and existing is None else ("legacy_unqualified" if quarantined else "legacy_qualified"),
            "facts_total": total,
            "facts_legacy": len(legacy) + (int(existing.get("facts_legacy", 0)) if existing else 0),
            "facts_rewritten": len(legacy),
            "edges": edges,
            "quarantined": quarantined,
            "runs": (int(existing.get("runs", 1)) if existing else 0) + 1,
            "completed_at": self._clock.now(),
        }
        if legacy or existing is not None:
            self.extension_state[LEGACY_UPGRADE_KEY] = dict(record)
        self._derived_taint_memo = None
        self._deleted_lineage_cache = None
        self._semantic_slot_index = None
        return dict(record)

    @staticmethod
    def _derivation_refs(fact: Fact) -> tuple[str, ...]:
        """The references deletion taint follows for ``fact``: its recorded canonical
        derivation (#809). A fact persisted before the derivation was recorded keeps its
        ``episode_uuids`` as the dependency set, exactly as before: existing data is never
        silently released from deletion completeness."""
        record = (fact.attributes or {}).get(DERIVATION_KEY)
        if isinstance(record, Mapping) and isinstance(record.get("bound"), (list, tuple)):
            return tuple(str(ref) for ref in record["bound"])
        return tuple(fact.episode_uuids)

    # -- write-time semantics (#550) ----------------------------------------

    def _write_scope(self, proposal: policy.Proposal) -> dict:
        domain_refs = tuple(proposal.isolation_domain_refs) or ((proposal.scope,) if proposal.scope else (self._tenant,))
        required_domains = tuple(dict.fromkeys(proposal.required_isolation_domain_refs))
        if required_domains and not set(required_domains).issubset(set(domain_refs)):
            raise ValueError("required isolation domains must also be bound isolation domains")
        return {
            "domain_refs": domain_refs,
            "required_domain_refs": required_domains,
            "project_ref": proposal.project_ref,
            "task_ref": proposal.task_ref,
            "purpose": proposal.purpose,
        }

    def _interpret_write(
        self, uuid: str, memory_ref: str, fact_text: str, declared: "Mapping[str, str] | None", scope: dict,
        typed_write: "Mapping[str, object] | None" = None,
    ) -> dict:
        """Typed write-time evidence: interpretation, then same-slot classification.

        Evidence only. Nothing here mutates another fact, refuses, supersedes, or
        changes currentness; a ``state_change`` proposal is applied only by an explicit
        governed correction. A write carrying a typed proposition (#732 R3) is
        classified by classifier 1.1.0 instead of the interpreted slot logic; a write
        without one (including a failed extraction) takes the unchanged 1.0.0 path.
        """

        interpretation = semantics.interpret_write(fact_text, declared_temporal=declared)
        typed_write = typed_write or {}
        if typed_write.get("typed_proposition"):
            return self._interpret_typed_write(interpretation, uuid, memory_ref, fact_text, declared, scope,
                                               typed_write)
        if typed_write:
            interpretation.update({key: typed_write.get(key) for key in ("typed_proposition", "extraction")})
        slots = {semantics.write_slot(interpretation)} | semantics.ended_slots(interpretation)
        slots.discard(None)
        retained = []
        if slots:
            index = self._semantic_index()
            keys = [self._semantic_key(slot, scope) for slot in slots]
            candidates = {}
            for key in keys:
                candidates.update(index.get(key, {}))
            for other in sorted(candidates):
                other_ref = self._retained_ref(other, memory_ref, scope)
                if other_ref is not None:
                    retained.append((other, other_ref, candidates[other]))
        relations = semantics.classify_write(
            interpretation, uuid, fact_text, retained, observed_at=(declared or {}).get("observed_at")
        )
        interpretation.update(semantics.bounded_relations(relations))
        return interpretation

    def _retained_ref(self, other: str, memory_ref: str, scope: dict) -> str | None:
        """The retained-fact filter: the other fact's memory ref when it may be related, else None.

        Lifecycle maps decide currentness: a governed correction or state change moves the
        memory's current fact, and forget/dispute are recorded here.
        """

        other_ref = self._fact_memory.get(other)
        if other_ref is None or other_ref == memory_ref or self._current_fact_by_memory.get(other_ref) != other:
            return None
        if other in self._tombstones or other in self._disputed:
            return None
        if not self._same_semantic_scope(self._fact_scope.get(other), scope):
            return None
        return other_ref

    def typed_candidates(self, proposal: policy.Proposal, fact_uuids: Sequence[str]) -> list[tuple[str, str]]:
        """#732 R2: ``(uuid, text)`` for admitted facts that pass the retained filter for this write.

        Same tenant and scope (including ``task_ref``), current, not disputed, not tombstoned,
        in the order given (the writer's governed-recall admission order).
        """

        scope = self._write_scope(proposal)
        out = []
        for fact_uuid in dict.fromkeys(fact_uuids):
            fact = self._substrate.get_fact(fact_uuid)
            if fact is None or fact.group_id != self._tenant:
                continue
            if self._retained_ref(fact_uuid, proposal.target_reference, scope) is not None:
                out.append((fact_uuid, fact.fact_text))
        return out

    def _interpret_typed_write(self, interpretation: dict, uuid: str, memory_ref: str, fact_text: str,
                               declared: "Mapping[str, str] | None", scope: dict,
                               typed_write: "Mapping[str, object]") -> dict:
        """Classifier 1.1.0 (#732 R3): typed-slot and confirmed-link relations only."""

        record = dict(typed_write["typed_proposition"])
        extraction = typed_write.get("extraction")
        reasons = typed.typed_ineligible_reasons(interpretation, record)
        link_uuid = record.get("updates_fact_uuid")
        allowed_link = link_uuid if link_uuid in ((extraction or {}).get("candidate_uuids") or ()) else None
        candidates = set(self._semantic_index().get(self._semantic_key(record["slot"], scope), {}))
        if allowed_link:
            candidates.add(allowed_link)
        retained = []
        for other in sorted(candidates):
            other_ref = self._retained_ref(other, memory_ref, scope)
            fact = self._substrate.get_fact(other) if other_ref is not None else None
            if fact is not None and fact.group_id == self._tenant:
                stored = (fact.attributes or {}).get(semantics.WRITE_SEMANTICS_KEY)
                retained.append((other, other_ref, fact.fact_text, stored))
        link = (str(link_uuid), self._fact_memory.get(str(link_uuid), "")) if link_uuid else None
        relations = typed.classify_typed(record, reasons, uuid, fact_text, retained, link=link,
                                         link_is_candidate=allowed_link is not None,
                                         observed_at=(declared or {}).get("observed_at"))
        interpretation["classifier"] = {"version": semantics.TYPED_CLASSIFIER_VERSION}
        interpretation.update(semantics.bounded_relations(relations))
        interpretation["typed_proposition"] = record
        interpretation["typed_ineligible_reasons"] = reasons
        if extraction is not None:
            interpretation["extraction"] = extraction
        return interpretation

    @staticmethod
    def _typed_summary(stored: "Mapping[str, object] | None") -> dict | None:
        record = (stored or {}).get("typed_proposition")
        return {"typed_proposition": dict(record)} if record else None

    @staticmethod
    def _same_semantic_scope(other: dict | None, scope: dict) -> bool:
        if not other:
            return False
        return (
            set(other.get("domain_refs", ())) == set(scope["domain_refs"])
            and other.get("project_ref", "") == scope.get("project_ref", "")
            and other.get("task_ref", "") == scope.get("task_ref", "")
        )

    @staticmethod
    def _semantic_key(slot: str, scope: dict | None) -> str:
        scope = scope or {}
        return json.dumps([slot, sorted(scope.get("domain_refs", ())), scope.get("project_ref") or "",
                           scope.get("task_ref") or ""])

    def _semantic_index(self) -> dict[str, dict[str, dict]]:
        if self._semantic_slot_index is None:
            index: dict[str, dict[str, dict]] = {}
            for fact in getattr(self._substrate, "all_facts", lambda: ())():
                if fact.group_id != self._tenant:
                    continue
                stored = (fact.attributes or {}).get(semantics.WRITE_SEMANTICS_KEY)
                summary = semantics.index_summary(stored)
                if summary is not None:
                    key = self._semantic_key(semantics.write_slot(summary), self._fact_scope.get(fact.uuid))
                    index.setdefault(key, {})[fact.uuid] = summary
                typed_summary = self._typed_summary(stored)
                if typed_summary is not None:
                    key = self._semantic_key(typed_summary["typed_proposition"]["slot"], self._fact_scope.get(fact.uuid))
                    index.setdefault(key, {})[fact.uuid] = typed_summary
            self._semantic_slot_index = index
        return self._semantic_slot_index

    def _semantics_visible(self, fact_uuid: str, context: RecallContext) -> Fact | None:
        """Interpretation evidence is readable only where the fact itself could be recalled
        from: same tenant, domain-eligible for the caller, and not deleted."""

        fact = self._substrate.get_fact(fact_uuid)
        if fact is None or fact.uuid in self._tombstones:
            return None
        if any(source_ref in self._tombstones for source_ref in self._derivation_refs(fact)):
            return None
        # #776: an earlier version of a deleted memory (or a fact derived from
        # one) is as unreadable here as it is at recall admission.
        if self._deleted_lineage_reason(fact) is not None:
            return None
        return fact if self.domain_eligible(fact, context) else None

    def write_semantics(self, fact_uuid: str, context: RecallContext) -> dict | None:
        fact = self._semantics_visible(fact_uuid, context)
        if fact is None:
            return None
        value = semantics.expanded_form((fact.attributes or {}).get(semantics.WRITE_SEMANTICS_KEY))
        return json.loads(json.dumps(value)) if value is not None else None

    def current_governed_typed_claim(
        self, fact_uuid: str, context: RecallContext,
    ) -> tuple[bool, dict | None]:
        """Current admission recheck plus eligible persisted typed value evidence.

        This is a read-only capability for downstream mechanical diagnostics.
        The boolean is current admission visibility, NOT truth or retained
        source authority. A typed slot is descriptive write evidence only.
        Historical/as-of facts are conservatively omitted from this method;
        a future temporal sufficiency observer needs an explicit admission
        mode and separate qualification before recognizing them.
        """
        if not isinstance(context, RecallContext) or not isinstance(fact_uuid, str) or not fact_uuid:
            raise TypeError("fact identity and recall context are required")
        fact = self._substrate.get_fact(fact_uuid)
        if (fact is None or fact.is_transaction_expired
                or self._admission_refusal(fact, context) is not None):
            return False, None
        # A second visibility gate is intentional; read-only semantics must
        # respect source tombstones, tenant/project/task and shared membership.
        stored = self.write_semantics(fact_uuid, context)
        if not isinstance(stored, dict):
            return True, None
        record = stored.get("typed_proposition")
        if not isinstance(record, dict) or record.get("basis") != typed.CALLER_DECLARED:
            return True, None
        if stored.get("typed_ineligible_reasons"):
            return True, None
        fields = (
            "subject", "attribute", "value", "assertion", "cardinality",
            "flags", "replaces_value",
        )
        if not all(field in record for field in (*fields, "slot")):
            return True, None
        try:
            validated = typed.validate({field: record[field] for field in fields})
            if any(validated["flags"].values()):
                return True, None
            slot = typed.typed_slot(validated["subject"], validated["attribute"])
        except (ValueError, TypeError, KeyError):
            return True, None
        if slot != record.get("slot"):
            return True, None
        return True, {
            "slot": slot,
            "value": validated["value"],
            "cardinality": validated["cardinality"],
            "assertion": validated["assertion"],
        }

    def current_typed_slot_obstacles(
        self, slots: tuple[str, ...], admitted_refs: tuple[str, ...],
        context: RecallContext,
    ) -> dict[str, dict[str, int]]:
        """Read-only census of *currently admissible* typed-slot blockers.

        Eligibility for supporting a claim is intentionally different from
        visibility as counter-evidence. Excluded/extracted/hedged typed claims
        cannot confer support but may prevent a false completeness conclusion.
        Scan all current admissible facts, not merely the retrieval top-k.
        Unknown untyped competitors remain outside the typed slot census,
        therefore this probe NEVER certifies closed-world sufficiency.
        """
        if (type(slots) is not tuple or type(admitted_refs) is not tuple
                or not isinstance(context, RecallContext)
                or any(type(item) is not str or not item for item in slots + admitted_refs)):
            raise TypeError("typed slot audit requires typed identifiers and recall context")
        selected = set(slots)
        admitted = set(admitted_refs)
        if len(selected) != len(slots) or len(admitted) != len(admitted_refs):
            raise ValueError("typed slot audit does not accept duplicate identities")
        counters: dict[str, dict[str, int]] = {
            key: {
                "eligible_unretrieved": 0,
                "qualified_counter_evidence": 0,
                "declared_temporal_boundary": 0,
            }
            for key in sorted(selected)
        }
        reader = getattr(self._substrate, "all_facts", None)
        if not callable(reader):
            raise RuntimeError("cannot audit typed slot without complete substrate enumeration")
        # The write-maintained semantic index maps a scoped canonical slot
        # to persisted fact IDs. Iterating all_facts() here forced SQLite to
        # deserialize the entire database on EVERY observation, even when only
        # one slot was requested. The index is only a candidate generator:
        # independently recheck each indexed fact against current admission.
        for scoped_key, indexed in self._semantic_index().items():
            try:
                indexed_slot = json.loads(scoped_key)[0]
            except (TypeError, ValueError, IndexError, KeyError):
                # An index whose key cannot be interpreted is not a reliable
                # proof of completeness. Refuse to synthesize a clean audit.
                raise RuntimeError("malformed semantic slot index key")
            if indexed_slot not in selected:
                continue
            for fact_uuid in indexed:
                fact = self._substrate.get_fact(fact_uuid)
                if (fact is None or fact.is_transaction_expired
                        or self._admission_refusal(fact, context) is not None):
                    continue
                stored = self.write_semantics(fact.uuid, context)
                if not isinstance(stored, dict):
                    continue
                record = stored.get("typed_proposition")
                if not isinstance(record, dict) or record.get("slot") != indexed_slot:
                    continue
                # An ineligible stored proposition cannot support a value,
                # but still remains counter-evidence for the same slot.
                declared = (fact.attributes or {}).get(DECLARED_TEMPORAL_KEY) or {}
                valid_from = parse_time(declared.get("valid_from"))
                created_at = parse_time(fact.created_at)
                if (declared.get("valid_until")
                        or (declared.get("valid_from") and
                            (valid_from is None or created_at is None
                             or valid_from > created_at))):
                    counters[indexed_slot]["declared_temporal_boundary"] += 1
                if (record.get("basis") != typed.CALLER_DECLARED
                        or stored.get("typed_ineligible_reasons")
                        or not isinstance(record.get("flags"), dict)
                        or any(record["flags"].values())):
                    counters[indexed_slot]["qualified_counter_evidence"] += 1
                if fact.uuid not in admitted:
                    counters[indexed_slot]["eligible_unretrieved"] += 1
        return counters

    def current_governed_typed_slot(
        self, fact_uuid: str, context: RecallContext,
    ) -> tuple[bool, str | None]:
        """Compatibility reader: no extra reads and no policy bypass."""
        permitted, claim = self.current_governed_typed_claim(fact_uuid, context)
        return permitted, claim["slot"] if claim is not None else None

    def governed_applied_transition_witnesses(
        self, admitted_fact_uuids: Sequence[str], context: RecallContext,
    ) -> tuple["GovernedTransitionWitness", ...]:
        """Read-only #644 committed-correction witnesses for visible admitted facts.

        This does not establish query membership for a caller-tampered list,
        interpret competing value meanings, or identify immediate successors.
        Only source and current replacement facts that still pass CURRENT
        admission and belong to the supplied admitted set are considered.
        The prior invalid fact is inspected only within the same reader scope,
        and its text/value is never returned.
        """
        from .governed_transition_witness import (
            GovernedTransitionWitness, inspect_committed_replacement,
        )

        if not isinstance(context, RecallContext):
            raise TypeError("governed transition inspection requires a recall context")
        if not isinstance(admitted_fact_uuids, (tuple, list)) or any(
            not isinstance(ref, str) for ref in admitted_fact_uuids
        ):
            raise TypeError("governed transition inspection requires admitted fact identities")
        if len(set(admitted_fact_uuids)) != len(admitted_fact_uuids):
            raise ValueError("duplicate admitted fact reference")
        admitted = set(admitted_fact_uuids)
        witnesses: dict[tuple[str, str], GovernedTransitionWitness] = {}
        for source_ref in sorted(admitted):
            source_visible, source_claim = self.current_governed_typed_claim(source_ref, context)
            if not source_visible or source_claim is None or source_claim["assertion"] != "change":
                continue
            source_memory = self._fact_memory.get(source_ref)
            if not source_memory or self._current_fact_by_memory.get(source_memory) != source_ref:
                continue
            source_semantics = self.write_semantics(source_ref, context) or {}
            for relation in source_semantics.get("relations", ()):
                if not isinstance(relation, dict):
                    continue
                prior_ref = relation.get("other_fact_uuid")
                proposal = relation.get("proposal")
                if not isinstance(prior_ref, str) or not isinstance(proposal, dict):
                    continue
                # The old fact is invalid, so CURRENT admission cannot be used
                # to access it. Require the identical tenant/domain/task scope,
                # no tombstone/dispute, and an actual event-invalid prior.
                prior = self._semantics_visible(prior_ref, context)
                if (prior is None or prior.group_id != self._tenant
                        or not prior.is_event_invalid or prior_ref in self._disputed
                        or not self._same_semantic_scope(
                            self._fact_scope.get(source_ref), self._fact_scope.get(prior_ref)
                        )):
                    continue
                target_memory = self._fact_memory.get(prior_ref)
                if not target_memory or target_memory != proposal.get("target_reference"):
                    continue
                current_target_ref = self._current_fact_by_memory.get(target_memory)
                # Current target must be present in the original admitted list:
                # the observer cannot silently discover and export hidden facts.
                if current_target_ref not in admitted:
                    continue
                successor = self._substrate.get_fact(current_target_ref)
                if (successor is None or successor.is_transaction_expired
                        or self._admission_refusal(successor, context) is not None
                        or not self._same_semantic_scope(
                            self._fact_scope.get(prior_ref),
                            self._fact_scope.get(current_target_ref),
                        )):
                    continue
                record = self.replacement_record(prior_ref)
                if not record:
                    continue
                witness = inspect_committed_replacement(
                    source_fact_ref=source_ref,
                    prior_fact_ref=prior_ref,
                    current_target_fact_ref=current_target_ref,
                    source_slot=source_claim["slot"],
                    relation=relation,
                    replacement=record,
                )
                if witness is not None:
                    witnesses[(witness.proposal_ref, witness.prior_fact_ref)] = witness
        return tuple(witnesses[key] for key in sorted(witnesses))

    def semantic_proposals(self, context: RecallContext) -> list[dict]:
        """Every write-time ``state_change`` proposal with its status derived now.

        ``open``: the proposal's target is still that memory's current fact and the
        source write is still current. ``applied``: a governed correction cited it.
        ``stale``: anything else. Status is derived from lifecycle state; the
        proposal itself is immutable write-time evidence.
        """

        proposals = []
        for fact in getattr(self._substrate, "all_facts", lambda: ())():
            if self._semantics_visible(fact.uuid, context) is None:
                continue
            value = (fact.attributes or {}).get(semantics.WRITE_SEMANTICS_KEY) or {}
            for relation in value.get("relations", ()):
                proposal = relation.get("proposal")
                if not proposal or self._semantics_visible(proposal["target_fact_uuid"], context) is None:
                    continue
                proposals.append({**json.loads(json.dumps(proposal)), "status": self._proposal_status(proposal),
                                  "classification": relation["classification"], "basis": relation["basis"],
                                  "slot": relation["slot"]})
        return sorted(proposals, key=lambda item: item["proposal_id"])

    def cross_fact_applicability(self, admitted, intent) -> dict:
        """#671 C2: cross-fact currentness evidence for an explicit-current recall (pure read)."""

        from .temporal_order_constraints import explicit_current_profile

        return cross_fact.evaluate(
            admitted,
            intent,
            fact_lookup=self._substrate.get_fact,
            proposal_status=self._proposal_status,
            fact_scope=self._fact_scope.get,
            same_scope=self._same_semantic_scope,
            explicit_current=explicit_current_profile,
        )

    def _proposal_status(self, proposal: dict) -> str:
        target, source = proposal["target_fact_uuid"], proposal["source_fact_uuid"]
        record = self.replacement_record(target)
        if record and proposal["proposal_id"] in record.get("evidence_refs", ()):
            return "applied"
        source_ref = self._fact_memory.get(source)
        live = lambda uuid, ref: (
            ref is not None and self._current_fact_by_memory.get(ref) == uuid
            and uuid not in self._tombstones and uuid not in self._disputed
        )
        return "open" if live(target, proposal["target_reference"]) and live(source, source_ref) else "stale"

    # -- read path ------------------------------------------------------

    def governed_recall(self, query: str, context: RecallContext | None = None) -> AdmissionResult:
        """Retrieve candidates, then admit only what current authority allows.

        Tenant partitioning is enforced before retrieval. Logical isolation
        domains, mandatory compartment constraints, shared-space membership,
        project, and task are evaluated at admission because the in-memory
        substrate is trusted to return same-tenant candidates for policy
        evaluation. Candidate presence remains distinct from admission authority.
        """
        context = context or RecallContext(target_domain_refs=(self._tenant,))
        evaluated_at = self._clock.now()
        result = AdmissionResult(
            policy_version=policy.POLICY_VERSION, evaluated_at=evaluated_at
        )
        result.candidate_policy = candidate_policy_evidence()
        correlation = self._ids.next()
        for fact, _score in eligible_search(
            self._substrate, query, self._tenant, lambda fact: self.domain_eligible(fact, context),
            lambda uuid, group_id: self.domain_eligible_identity(uuid, group_id, context),
        ):
            result.candidates.append(fact.uuid)
            refusal = self._admission_refusal(fact, context)
            if refusal:
                result.refusals[fact.uuid] = refusal
            else:
                result.admitted.append(fact.uuid)
            # GAP-SEC-02 (LD4): record the built-in decision. Every refusal
            # reason was previously computed and discarded -- ContextualRecall-
            # Adapter only ever sees candidates that already passed, so built-in
            # decisions were recorded by neither layer.
            result.decisions[fact.uuid] = self._recall_decision(
                fact.uuid, context, refusal, evaluated_at
            )
        self.events.append(
            self._recall_event(query, context, result, correlation, evaluated_at)
        )
        return result

    def _recall_decision(
        self,
        candidate_ref: str,
        context: RecallContext,
        refusal: str | None,
        evaluated_at: str,
        historical_evidence: bool = False,
    ) -> dict:
        """A built-in admission decision in the canonical recall-decision shape.

        Reuses `contextual-recall-admission.schema.json` rather than inventing a
        record, so both recall layers speak one vocabulary.
        """
        decision = {
            "schema_version": "1.0.0",
            "profile_version": "0.1.0",
            "decision_id": self._ids.next(),
            "candidate_ref": candidate_ref,
            "policy": {
                # LD6: the recall path does not call policy.evaluate. Recording
                # "evaluated" would fabricate a decision the reference never
                # made; of the four enum members, "unavailable" is the honest
                # one -- no contextual policy was available to evaluate. A value
                # meaning "built-in admission" does not exist in the schema and
                # belongs to Sprint 4 / GAP-ARCH-01.
                "policy_ref": "contextual-recall-policy:none",
                "policy_version": policy.POLICY_VERSION,
                "status": "unavailable",
                "selection_mode": "deterministic",
            },
            "context": {
                "target_domain_refs": list(context.target_domain_refs),
                "principal_ref": context.principal_ref,
                "project_ref": context.project_ref,
                "task_ref": context.task_ref,
                "purpose": context.purpose,
                "destination_ref": "",
            },
            "outcome": ("admit_with_warning" if historical_evidence else "admit") if refusal is None else "block",
            "reason_code": refusal or ("historical_evidence_not_current" if historical_evidence else "builtin_admission"),
            "evidence_refs": [],
            "evaluated_at": evaluated_at,
            "interpretation": {
                "authority_effect": "current_recall_only",
                "prior_admission_authority": "none",
                "memory_mutation": "not_performed",
                "relevance_authority": "none",
                "risk_signal_authority": "none",
            },
        }
        receipts.validate("contextual-recall-admission.schema.json", decision)
        return decision

    def _recall_event(
        self,
        query: str,
        context: RecallContext,
        result: AdmissionResult,
        correlation: str,
        evaluated_at: str,
    ) -> dict:
        """One governance record per governed recall.

        Field placement is dictated by the schema, which sets
        `additionalProperties: False`: only named properties at top level, and
        the rest under `payload` (`additionalProperties: true`).
        `signal_type`/`signal_semantics` are the literals docs/34:136 requires.
        """
        # `receipts.build_audit_event` is the commit-path builder: it requires a
        # single `memory_id` and supports neither `principal`, `signal`, nor
        # `payload`. A recall event legitimately spans many candidates and has no
        # single memory_id -- docs/34 puts `memory_id` on the per-unit decisions,
        # which `_recall_decision` carries. So the document is built here and
        # validated against the same schema, rather than widening the commit
        # builder for a shape it does not model.
        document = {
            "schema_version": "1.0.0",
            "event_id": self._ids.next(),
            "event_type": "memory.recall",
            "event_version": "1.0.0",
            "timestamp": evaluated_at,
            "component": "governed-adapter",
            "correlation_id": correlation,
            "principal": context.principal_ref,
            "policy_version": policy.POLICY_VERSION,
            "signal": {
                "signal_type": "recall_admission",
                "signal_semantics": (
                    f"{len(result.admitted)} of {len(result.candidates)} candidates admitted"
                ),
            },
            "payload": {
                "query": query,
                "target_domain_refs": list(context.target_domain_refs),
                "project_ref": context.project_ref,
                "task_ref": context.task_ref,
                "purpose": context.purpose,
                "candidate_policy": dict(result.candidate_policy or candidate_policy_evidence()),
                "candidate_count": len(result.candidates),
                "admitted_count": len(result.admitted),
                "outcomes": {
                    uuid: ("admit" if uuid in result.admitted else result.refusals[uuid])
                    for uuid in result.candidates
                },
            },
        }
        receipts.validate("memory-audit-event.schema.json", document)
        return document

    def domain_eligible(self, fact: Fact | None, context: RecallContext) -> bool:
        """The #548 prefilter: the domain-eligibility conditions admission itself applies."""

        return fact is not None and self._domain_eligibility_refusal(fact, context) is None

    def domain_eligible_identity(self, fact_uuid: str, group_id: str, context: RecallContext) -> bool:
        """The same #548 prefilter evaluated on a fact's identity alone (#591).

        Domain eligibility reads only the fact's tenant and uuid; scope comes from this
        adapter's canonical ``_fact_scope``. A substrate can therefore apply it before
        materializing a fact. It is exactly ``domain_eligible`` for any fact with that
        identity, and it grants nothing: admission still evaluates every candidate.
        """

        return self._domain_identity_refusal(fact_uuid, group_id, context) is None

    def _admission_refusal(
        self,
        fact: Fact,
        context: RecallContext,
        mode: str = CURRENT_STATE_ADMISSION,
        target_seconds: float | None = None,
    ) -> str | None:
        if fact.group_id != self._tenant:
            return "out_of_scope"
        if fact.uuid in self._tombstones:
            return "tombstoned"
        if any(source_ref in self._tombstones for source_ref in self._derivation_refs(fact)):
            return "derived_from_tombstoned_source"
        # #776 P0: the tombstone is recorded against the *current fact*,
        # but deletion belongs to the durable logical memory. Historical
        # state-change predecessors have different fact UUIDs; without
        # checking their canonical fact->memory binding, explicit historical
        # admission could resurrect previously deleted memory contents.
        #
        # Scope is checked before exposing this reason. A record whose
        # logical memory was not reliably bound is NOT assumed to share
        # deletion state based on matching words or other guesses.
        #
        # The deleted lineage is the set of facts bound to the memory when it
        # was deleted (indexed, so the check is O(1) per candidate); a later
        # governed re-creation of the same memory id is a new lineage.
        deleted_reason = self._deleted_lineage_reason(fact)
        if deleted_reason is not None:
            return self._domain_eligibility_refusal(fact, context) or deleted_reason
        if fact.is_event_invalid:
            historical = self._historical_evidence_refusal(fact, mode, target_seconds)
            if historical is not None:
                return historical
        if fact.uuid in self._disputed:
            return "disputed"
        return self._domain_eligibility_refusal(fact, context)

    def _record_replacement(
        self,
        current: Fact,
        proposal: policy.Proposal,
        replacement_kind: str,
        temporal: "Mapping[str, str] | None",
        replaced_at: str,
    ) -> None:
        prior_declared = dict((current.attributes or {}).get(DECLARED_TEMPORAL_KEY) or {})
        effective = dict(temporal or {}).get("valid_from")
        self.extension_state.setdefault(REPLACEMENT_RECORDS_KEY, {})[current.uuid] = {
            "kind": replacement_kind,
            "memory_id": proposal.target_reference,
            "proposal_id": proposal.proposal_id,
            "evidence_refs": list(proposal.evidence_refs),
            "replaced_at": replaced_at,
            "valid_from": prior_declared.get("valid_from"),
            "valid_until": effective,
            "valid_until_basis": "replacement_declared_valid_from" if effective else "replacement_time",
        }

    def replacement_record(self, fact_uuid: str) -> dict | None:
        record = (self.extension_state.get(REPLACEMENT_RECORDS_KEY) or {}).get(fact_uuid)
        return dict(record) if record else None

    def lineage_visible(self, fact_uuid: str, context: RecallContext) -> bool:
        """#774: may this reader see the fact as current OR as historical evidence?"""
        fact = self._substrate.get_fact(fact_uuid) if isinstance(fact_uuid, str) and fact_uuid else None
        if fact is None or not isinstance(context, RecallContext):
            return False
        return (self._admission_refusal(fact, context) is None
                or self._admission_refusal(fact, context, HISTORICAL_EVIDENCE_ADMISSION, None) is None)

    def lineage_head(self, fact_uuid: str, context: RecallContext) -> str | None:
        """#774: the current governed version of this fact's memory, if visible.

        None when the memory was deleted, has no current version, or the
        reader may not see it.
        """
        # #774 x #776 integration: a generation is fact identity plus deletion membership,
        # never the memory id alone (a re-created id starts a new, admissible lineage). A
        # fact in a deleted generation has no head; a live fact's head is its memory's
        # current fact, which is necessarily in the same live generation.
        memory = self._fact_memory.get(fact_uuid) if isinstance(fact_uuid, str) else None
        if memory is None or self.memory_deleted(fact_uuid):
            return None
        head = self._current_fact_by_memory.get(memory)
        if head is None or self.memory_deleted(head):
            return None
        return head if self.lineage_visible(head, context) else None

    def memory_deleted(self, fact_uuid: str) -> bool:
        """#774: is this fact covered by a governed deletion (#776 lineage semantics)?

        The same canonical decision admission and ``write_semantics`` use: the fact itself,
        its deleted generation, or a provenance chain to one. A physically erased fact is
        deleted iff a deletion record covers it.
        """
        if not isinstance(fact_uuid, str) or not fact_uuid:
            return False
        if fact_uuid in self._tombstones:
            return True
        fact = self._substrate.get_fact(fact_uuid)
        if fact is None:
            return fact_uuid in self._deleted_lineage() if self._tombstones else False
        return self._deleted_lineage_reason(fact) is not None

    def _erased_generation_members(self, memory: str) -> set[str]:
        """Facts covered by a HEAD deletion of ``memory`` (a whole generation).

        A head was never replaced, so its tombstone key has no replacement record; a
        superseded-version deletion's key does. Only whole generations can be dropped
        from ordering safely, because a re-creation always follows them.
        """
        members: set[str] = set()
        for key, record in self._tombstones.items():
            if record.get("memory_id") != memory or self.replacement_record(key) is not None:
                continue
            members.add(key)
            members.update(str(ref) for ref in record.get("deleted_fact_uuids") or ())
        return members

    def version_in_effect(self, memory_id: str, instant: str, context: RecallContext) -> str | None:
        """#774 strict as-of target: the version of ``memory_id`` in effect at ``instant``.

        Versions are placed in governed write order; the version in effect is the last one
        written at or before the instant. It resolves only when that version is visible to
        this reader as current or historical evidence. A version later corrected as false
        never held, so it resolves nothing (the other versions still do); a deleted version
        is a barrier, so an instant at which it was in effect resolves nothing rather than
        an older version (the same rule as the predecessor walk). Unknown, out-of-scope or
        deleted memories and instants before the memory existed resolve to None,
        indistinguishably; an erased superseded version fails closed.
        """
        target = parse_time(instant) if isinstance(instant, str) else None
        if target is None or not isinstance(memory_id, str):
            return None
        versions = []
        erased_generations = self._erased_generation_members(memory_id)
        for uuid, owner in self._fact_memory.items():
            if owner != memory_id:
                continue
            fact = self._substrate.get_fact(uuid)
            if fact is None:
                if uuid in erased_generations:
                    continue  # an erased EARLIER generation: entirely before any live fact
                return None  # erased superseded version or unexplained gap: cannot place a barrier
            when = parse_time(fact.created_at)
            if when is None:
                return None
            deleted = self.memory_deleted(uuid)
            record = self.replacement_record(uuid)
            never_held = record is not None and record.get("kind") == ERROR_CORRECTION
            if not deleted and not never_held and not self.lineage_visible(uuid, context):
                return None
            versions.append((when, uuid, deleted, never_held))
        in_effect = [entry for entry in sorted(versions) if entry[0] <= target]
        if not in_effect:
            return None
        _when, chosen, deleted, never_held = in_effect[-1]
        if deleted or never_held:
            return None
        return chosen

    def governed_state_change_predecessor(self, fact_uuid: str, context: RecallContext) -> str | None:
        """#774: the immediate predecessor of ``fact_uuid`` through governed lineage.

        Walks the fact's logical memory backwards in governed write order.
        A version replaced by an ERROR correction never held and is skipped.
        The first version replaced by a STATE CHANGE is the immediate
        predecessor, returned only if canonical historical admission admits
        it to this reader; otherwise nothing is returned (never an older
        version instead). A memory with a deletion tombstone yields nothing.
        This is lineage only: no causal or explanatory relation is implied.
        """
        if not self.lineage_visible(fact_uuid, context):
            return None
        memory = self._fact_memory.get(fact_uuid)
        if memory is None or self.memory_deleted(fact_uuid):
            return None
        versions = []
        erased_generations = self._erased_generation_members(memory)
        for uuid, owner in self._fact_memory.items():
            if owner != memory:
                continue
            fact = self._substrate.get_fact(uuid)
            if fact is None:
                if uuid in erased_generations:
                    continue  # an erased EARLIER generation: entirely before any live fact
                return None  # erased superseded version or unexplained gap: no barrier can be placed
            versions.append((parse_time(fact.created_at), uuid))
        if any(when is None for when, _ in versions):
            return None
        versions.sort()
        order = [uuid for _, uuid in versions]
        for uuid in reversed(order[:order.index(fact_uuid)]):
            if self.memory_deleted(uuid):
                return None  # generation boundary or deleted version: never cross, never skip
            record = self.replacement_record(uuid)
            if record is None:
                return None  # an earlier version that was never replaced: inconsistent lineage
            if record.get("kind") == ERROR_CORRECTION:
                continue
            fact = self._substrate.get_fact(uuid)
            if self._admission_refusal(fact, context, HISTORICAL_EVIDENCE_ADMISSION, None) is not None:
                return None
            return uuid
        return None

    def _historical_evidence_refusal(self, fact: Fact, mode: str, target_seconds: float | None) -> str | None:
        """#549: an event-invalid fact is admissible only as historical evidence of a
        governed state change, under explicit historical/as-of admission, inside its
        validity. Everything else stays refused.
        """

        if mode != HISTORICAL_EVIDENCE_ADMISSION:
            return "superseded_not_current"
        record = self.replacement_record(fact.uuid)
        if record is None:
            return "superseded_not_current"
        if record["kind"] == ERROR_CORRECTION:
            return "corrected_as_false"
        if target_seconds is not None:
            start = parse_time(record.get("valid_from"))
            end = parse_time(record.get("valid_until")) or parse_time(record.get("replaced_at"))
            if (start is not None and target_seconds < start) or (end is not None and target_seconds >= end):
                return "outside_historical_validity"
        return None

    def _domain_eligibility_refusal(self, fact: Fact, context: RecallContext) -> str | None:
        """Shared necessary conditions: tenant, scope metadata, isolation domains,
        shared-space membership, project, task. Full admission always re-applies them."""

        return self._domain_identity_refusal(fact.uuid, fact.group_id, context)

    def _domain_identity_refusal(self, fact_uuid: str, group_id: str, context: RecallContext) -> str | None:
        if group_id != self._tenant:
            return "out_of_scope"
        scope = self._fact_scope.get(fact_uuid)
        if scope is None:
            # GAP-ARCH-18 (LD1): docs/34:139 -- "candidates that arrive without
            # scope metadata are rejected from admission; unknown scope is
            # treated as out-of-scope, never as local". The string is dictated
            # by the JS runtime, which already refuses this case:
            # integrations/agent-memory-runtime/src/index.mjs:114.
            return "unknown_scope"
        return self._scope_refusal(scope, context)

    def _scope_refusal(self, scope: Mapping, context: RecallContext) -> str | None:
        """The five scope gates (isolation domains, required domains, shared membership,
        project, task) applied to one recorded scope under one context."""
        memory_domains = set(scope["domain_refs"])
        required_domains = set(scope.get("required_domain_refs", ()))
        target_domains = set(context.target_domain_refs)
        matching_domains = memory_domains.intersection(target_domains)
        if not target_domains or not matching_domains:
            return "isolation_domain_mismatch"
        if required_domains and not required_domains.issubset(target_domains):
            return "required_isolation_domain_missing"

        # A shared domain is still an isolation boundary. If all matching
        # routes are governed shared spaces, at least one must currently admit
        # the requesting principal as a member. Membership is necessary but
        # not sufficient; project/task/purpose gates continue below.
        shared_matches = {domain for domain in matching_domains if domain in self._shared_domain_members}
        if shared_matches == matching_domains:
            if not context.principal_ref:
                return "shared_space_membership_unresolved"
            if not any(context.principal_ref in self._shared_domain_members[domain] for domain in shared_matches):
                return "shared_space_non_member"

        memory_project = scope.get("project_ref", "")
        if memory_project and context.project_ref != memory_project:
            return "project_scope_mismatch"

        memory_task = scope.get("task_ref", "")
        if memory_task and context.task_ref != memory_task:
            return "task_scope_mismatch"

        return None

    def mark_disputed(self, fact_uuid: str) -> None:
        """In-memory harness primitive; durable runtimes must use governed_dispute()."""
        if getattr(self, "checkpoint_owner", None):
            raise RuntimeError("restart-safe adapters require governed_dispute; direct mark_disputed bypasses durable governance")
        self._disputed.add(fact_uuid)

    def _dispute_refusal(self, proposal: policy.Proposal, fact_uuid: str) -> str | None:
        fact = self._substrate.get_fact(fact_uuid)
        if fact is None:
            return "fact_not_found"
        if fact.group_id != self._tenant:
            return "cross_tenant_dispute"
        if not self.fact_eligible_for_writer(fact_uuid, proposal):
            return "fact_not_found"  # #786: indistinguishable from a fact that does not exist
        bound_memory = self._fact_memory.get(fact_uuid)
        if bound_memory is None:
            return "target_binding_unknown"
        if bound_memory != proposal.target_reference:
            return "target_binding_mismatch"
        if fact_uuid in self._tombstones or (self._tombstones and fact_uuid in self._deleted_lineage()):
            # a deleted generation is closed to further governed acts; decided before any live
            # head is consulted so the answer is the same whether or not another scope has
            # re-created the id (#786 v2 replay W7c)
            return "already_deleted"
        head = self._current_fact_by_memory.get(proposal.target_reference)
        if head is not None and head != fact_uuid and not self.fact_eligible_for_writer(head, proposal):
            return "fact_not_found"  # #786 (second review F-E): never moves another scope's live generation
        if fact_uuid in self._disputed:
            return "already_disputed"
        return None

    def governed_dispute(
        self,
        proposal: policy.Proposal,
        fact_uuid: str,
        *,
        evidence: "Sequence[EvidenceItem] | None" = None,
        attestation: policy.ExternalVerification | None = None,
    ) -> CommitResult:
        """Durably mark one bound fact disputed through the existing authority envelope.

        ``mark_disputed`` is a conflict-resolution action in repository doctrine but is
        not yet a closed public PAMA mutation enum. The public facade therefore classifies
        this bounded transition conservatively as ``other``; changing that enum is a
        separate contract/doctrine decision. The audit event records the actual dispute
        semantics and exact fact identity.
        """
        if proposal.operation != "other":
            raise ValueError("governed dispute requires conservative PAMA operation 'other'")

        correlation = self._ids.next()
        propose_event = self._event("memory.propose", proposal.target_reference, correlation)
        decision = self.evaluate_proposal(proposal, evidence=evidence, attestation=attestation)
        refusal = self._dispute_refusal(proposal, fact_uuid)
        authority = {
            "permitted_actions": list(decision.permitted_actions),
            "prohibited_actions": list(decision.prohibited_actions),
            "selection_mode": "none",
        }
        if refusal is not None:
            # a refused dispute is an audit record; the public history projection withholds its
            # correlation from the memory's readers (#786, second review F-E)
            authority["authority_refs"] = [WRITE_TARGET_REFUSED_REF]
        authorize_event = self._event(
            "memory.authorize",
            proposal.target_reference,
            correlation,
            causation_id=propose_event["event_id"],
            policy_version=decision.policy_version,
            authority=authority,
        )
        events = [propose_event, authorize_event]
        stale = refusal is None and self._is_stale(proposal)
        selected = self._select_action(decision, proposal, blocked_by_stale=stale or refusal is not None)
        committed = refusal is None and selected == proposal.operation
        if refusal is None and stale:
            refusal = "stale_decision"
        # #786: a refused dispute reports no version of a memory the writer may not act on
        before_state = "v0" if refusal is not None else f"v{self.visible_state_version(proposal)}"

        if committed:
            self._disputed.add(fact_uuid)
            self._state_version[proposal.target_reference] = self._state_version.get(proposal.target_reference, 0) + 1

        after_state = before_state if refusal is not None else f"v{self._state_version.get(proposal.target_reference, 0)}"
        receipt_id = self._ids.next()
        receipt = receipts.build_receipt(
            receipt_id=receipt_id,
            proposal=proposal,
            decision=decision,
            selected_action=selected,
            selection_mode=self._selector.mode if selected != receipts.NO_ACTION else "none",
            timestamp=self._clock.now(),
            before_state=before_state,
            after_state=after_state,
            rollback_ref=f"recovery:{proposal.target_reference}:{before_state}" if committed else None,
        )
        pama_decision = receipts.build_pama_decision(
            proposal,
            decision,
            selected,
            self._selector.mode if selected != receipts.NO_ACTION else None,
            receipt_id,
        )

        dispute_event = {
            "schema_version": "1.0.0",
            "event_id": self._ids.next(),
            "event_type": "memory.dispute",
            "event_version": "1.0.0",
            "timestamp": self._clock.now(),
            "component": "governed-adapter",
            "memory_id": proposal.target_reference,
            "correlation_id": correlation,
            "causation_id": authorize_event["event_id"],
            "policy_version": decision.policy_version,
            "receipt_ref": receipt_id,
            "payload": {
                "fact_uuid": fact_uuid,
                "proposal_id": proposal.proposal_id,
                "evidence_refs": list(proposal.evidence_refs),
                "committed": committed,
                "refusal": refusal,
                "operation_classification": "other",
            },
        }
        receipts.validate("memory-audit-event.schema.json", dispute_event)
        events.append(dispute_event)
        self.events.extend(events)

        return CommitResult(
            decision=decision,
            pama_decision=pama_decision,
            receipt=receipt,
            events=events,
            committed=committed,
            fact_uuid=fact_uuid if committed else None,
            refusal=refusal,
        )

    # -- canonical state accessors --------------------------------------

    def state_version(self, memory_id: str) -> int:
        return self._state_version.get(memory_id, 0)

    def public_state_version(self, memory_id: str) -> int:
        """The version a writer resolves its authority against and a receipt reports.

        #786 (independent review, P2 gate): versions are generation-relative. A memory with
        a live head reports its counter; a memory whose head was governed-deleted reports
        ``0`` -- the next generation starts fresh, so neither the re-creating writer's
        proposal nor its receipt nor the new generation's history carries the former
        generation's count. The deleted generation's own view keeps the version its
        deletion recorded (``public_deleted_version``).
        """
        return self._state_version.get(memory_id, 0)

    def current_fact_uuid(self, memory_id: str) -> str | None:
        return self._current_fact_by_memory.get(memory_id)

    def rejected_value_history(self, memory_id: str, fact_text: str) -> tuple[dict, ...]:
        return self._rejected_values.history(memory_id, fact_text)

    def tombstoned_ids(self) -> set[str]:
        return {record["memory_id"] for record in self._tombstones.values()}

    # -- #777 public read projection (identifiers only; admission and audit unchanged) --

    def has_governed_deletions(self) -> bool:
        """Whether any governed deletion exists, so a public projection may need to withhold."""
        return bool(self._tombstones)

    def public_identifier_withheld(self, ref: object, context: RecallContext | None = None) -> bool:
        """Must an ordinary caller-facing read withhold this fact identifier?

        True for every fact of a deleted generation (head, earlier versions, erased
        versions) and for facts whose canonical derivation leads to one. Canonical
        admission, tombstones and audit events are not changed by this projection.

        With the reader's ``context`` (#809): an identifier of a generation this reader could
        never have read (not eligible under the canonical scope recorded for it, which
        survives pruning and permanent deletion) is NOT withheld from that reader. No
        projection of this runtime serves such an identifier to that reader, so it can appear
        in the reader's view only as the reader's own input, and withholding it would answer
        whether that input names a deleted fact (F-R3-2). Without a context the predicate is
        the tenant-wide one.
        """
        if not isinstance(ref, str) or not ref or not self._tombstones:
            return False
        if (context is not None and ref in self._fact_scope
                and self._domain_identity_refusal(ref, self._tenant, context) is not None):
            return False
        if ref in self._tombstones or ref in self._deleted_lineage():
            return True
        fact = self._substrate.get_fact(ref) if ref in self._fact_memory else None
        return fact is not None and self._deleted_lineage_reason(fact) is not None

    def public_memory_withheld(self, memory_id: object, context: RecallContext | None = None) -> bool:
        """A logical memory id with deletion history and no live generation. With the reader's
        ``context`` (#809), only when a head deletion of that id was one this reader could have
        read (``public_deleted_version``); a deletion in a scope the reader could never read is
        not withheld from it, for the reason given in ``public_identifier_withheld``."""
        if not (isinstance(memory_id, str) and bool(self._tombstones)
                and self._current_fact_by_memory.get(memory_id) is None
                and memory_id in self.tombstoned_ids()):
            return False
        return context is None or self.public_deleted_version(memory_id, context) is not None

    def public_generation_start(self, memory_id: str) -> str | None:
        """When the live generation of ``memory_id`` began: the latest whole-generation
        (head) deletion time, or None if it never had one."""
        starts = [str(record.get("deleted_at") or "") for key, record in self._tombstones.items()
                  if record.get("memory_id") == memory_id and self.replacement_record(key) is None]
        return max(starts) if starts else None

    def public_current_visible(self, memory_id: str, context: RecallContext) -> bool:
        """May an ordinary reader know this memory exists? Its current fact must be in the
        reader's tenant/domain scope and outside every deleted lineage. (A disputed or
        otherwise refused current fact is still a known memory; deletion and scope are the
        privacy boundary, not admission.)"""
        head = self._current_fact_by_memory.get(memory_id) if isinstance(memory_id, str) else None
        fact = self._substrate.get_fact(head) if head else None
        return (fact is not None and fact.group_id == self._tenant
                and self._domain_eligibility_refusal(fact, context) is None
                and self._deleted_lineage_reason(fact) is None and fact.uuid not in self._tombstones)

    def public_deleted_visible(self, memory_id: object, context: RecallContext) -> bool:
        """May an ordinary reader know this memory was governed-deleted (docs/44 ``tombstoned``)?

        Only a reader who could have read the deleted head: the same tenant, and
        domain/project/task-eligible for the scope that head was written in (the canonical
        ``_fact_scope`` survives pruning and permanent deletion, so the check never needs
        the deleted content). A reader who is out of scope learns nothing, exactly as for
        a memory that never existed. The answer is one boolean: no deleted-generation
        identifier, timestamp or event is served with it (#777).

        The answer depends only on deletions of heads this reader could read, never on
        whether the id currently carries a live generation: a later generation written by
        another scope is invisible to this reader, so its creation and deletion must not
        flip this reader's view (a caller that can read the live head never reaches this
        question; see ``public_current_visible``).
        """
        return self.public_deleted_version(memory_id, context) is not None

    def public_deleted_version(self, memory_id: object, context: RecallContext) -> int | None:
        """The canonical state version recorded by the latest head deletion this reader could
        have read, or None when no such deletion exists. Recorded at deletion time so the
        value is stable under later activity by other scopes; a pre-recording tombstone
        reads as 0."""
        if not isinstance(memory_id, str) or not memory_id or not self._tombstones:
            return None
        deletions: list[tuple[str, int]] = []
        for ref, record in self._tombstones.items():
            if record.get("memory_id") != memory_id or self.replacement_record(ref) is not None:
                continue
            if self._domain_identity_refusal(ref, self._tenant, context) is None:
                recorded = record.get("state_version")
                version = int(recorded) if isinstance(recorded, int) and not isinstance(recorded, bool) else 0
                deletions.append((str(record.get("deleted_at") or ""), version))
        if not deletions:
            return None
        # the latest deletion this reader could read: versions are generation-relative (#786
        # P2 gate), so the newest generation's recorded version, not the largest, is served
        return max(deletions)[1]

    def _deleted_lineage(self) -> dict[str, str]:
        """#776: fact uuid -> deleted memory for every fact a governed deletion covers.

        Built once per tombstone-set change, so admission is O(1) per candidate
        however many deletions exist. Tombstones are never removed, and restore
        replaces the dicts, which the cache key observes.
        """
        key = (id(self._tombstones), len(self._tombstones), id(self._fact_memory))
        cached = getattr(self, "_deleted_lineage_cache", None)
        if cached is not None and cached[0] == key:
            return cached[1]
        index: dict[str, str] = {}
        for tombstone_ref, record in self._tombstones.items():
            memory_id = record.get("memory_id")
            index[tombstone_ref] = memory_id
            lineage = record.get("deleted_fact_uuids")
            if lineage is None:
                lineage = self._legacy_deleted_lineage(tombstone_ref, record)
            for ref in lineage:
                index[str(ref)] = memory_id
        self._deleted_lineage_cache = (key, index)
        return index

    def _legacy_deleted_lineage(self, tombstone_ref: str, record: Mapping) -> list[str]:
        """A pre-#776 tombstone names only the deleted fact. Fail closed: when it deleted the
        memory's head (a fact never replaced), every fact bound to that memory and written
        no later than the deletion belongs to the deleted lineage. A deleted superseded
        version (it has a replacement record) covers only itself."""

        memory_id = record.get("memory_id")
        if memory_id is None or self.replacement_record(tombstone_ref) is not None:
            return [tombstone_ref]
        deleted_at = record.get("deleted_at")
        lineage = [tombstone_ref]
        for ref, bound in self._fact_memory.items():
            if bound != memory_id or ref == tombstone_ref:
                continue
            fact = self._substrate.get_fact(ref)
            created = getattr(fact, "created_at", None)
            if not deleted_at or not created or created <= deleted_at:
                lineage.append(ref)
        return lineage

    def _deleted_lineage_reason(self, fact: Fact) -> str | None:
        if not self._tombstones:
            return None
        deleted = self._deleted_lineage()
        if fact.uuid in deleted:
            return "logical_memory_deleted"
        if any(self._derives_from_deleted(ref, deleted) for ref in self._derivation_refs(fact)):
            return "derived_from_deleted_logical_memory"
        return None

    def _derives_from_deleted(self, ref: str, deleted: Mapping[str, str]) -> bool:
        """Is ``ref`` a deleted fact, or a fact whose canonical derivation leads to one?

        Transitive over the bound derivation (``_derivation_refs``, #809), so a derivation of
        a derivation of a deleted version is refused too. Facts are immutable and deletions
        only add to the index, so results are memoised per index state; refs that are not
        facts (external evidence identifiers, ids nobody wrote) carry no deletion state.
        """
        # A negative answer could go stale without a new deletion for a fact whose dependency
        # set is its ``episode_uuids`` (persisted before #809): such provenance may cite an id
        # before that fact exists, and a later write can bind it to a deleted source. Every
        # governed write binds a fact, so the fact-binding count stays part of the key.
        memo_key = (getattr(self, "_deleted_lineage_cache", (None,))[0],
                    id(self._fact_memory), len(self._fact_memory))
        memo = getattr(self, "_derived_taint_memo", None)
        if memo is None or memo[0] != memo_key:
            memo = (memo_key, {})
            self._derived_taint_memo = memo
        taint = memo[1]
        if ref in taint:
            return taint[ref]
        stack, path, seen = [ref], [], set()
        result = False
        while stack:
            current = stack.pop()
            if current in seen:
                continue
            seen.add(current)
            if current in deleted or taint.get(current):
                result = True
                break
            if current in taint:
                continue
            path.append(current)
            fact = self._substrate.get_fact(current)
            if fact is not None:
                stack.extend(self._derivation_refs(fact))
        if result:
            taint[ref] = True  # only the queried root is known tainted on an early exit
        else:
            for item in path:
                taint[item] = False
        return result

    def _lineage_for_deletion(self, memory_id: str, fact_uuid: str) -> list[str]:
        """Deleting a memory's head deletes its whole live lineage; deleting a superseded
        version deletes only that version. Facts of an earlier deleted lineage are excluded
        so a later deletion never changes how an earlier one was governed."""

        if self._current_fact_by_memory.get(memory_id) != fact_uuid:
            return [fact_uuid]
        already = self._deleted_lineage() if self._tombstones else {}
        return sorted({fact_uuid} | {
            ref for ref, bound in self._fact_memory.items() if bound == memory_id and ref not in already})

    def record_correction(self, memory_id: str) -> int:
        """A correction advances canonical version; dependents become stale by relation."""
        self._state_version[memory_id] = self._state_version.get(memory_id, 0) + 1
        return self._state_version[memory_id]

    # -- deletion -------------------------------------------------------

    def _delete_refusal(self, proposal: policy.Proposal, fact_uuid: str) -> str | None:
        """Authority checks the delete path never performed (GAP-SEC-03).

        One substrate lookup answers existence (D5) and ownership (D4); the
        binding map answers whether the fact belongs to the memory the proposal
        claims (D2), which is also what stops a falsified tombstone (D3).
        """
        fact = self._substrate.get_fact(fact_uuid)
        if fact is None:
            return "fact_not_found"
        if fact.group_id != self._tenant:
            return "cross_tenant_delete"
        if not self.fact_eligible_for_writer(fact_uuid, proposal):
            # #786: a fact outside the writer's scope reads as absent, before the binding map
            # could confirm it exists. Ordered after the tenant check so LD4 still holds.
            return "fact_not_found"
        bound_memory = self._fact_memory.get(fact_uuid)
        if bound_memory is None:
            # Unknown provenance is not permission -- same stance as Loop 3's
            # unknown_scope on the read path.
            return "target_binding_unknown"
        if bound_memory != proposal.target_reference:
            return "target_binding_mismatch"
        if self._owner_refusal(proposal, fact_uuid) is not None:
            # #786 ownership: an owned lineage is revoked only by its owner or a governed delegate.
            return WRITE_TARGET_REFUSAL
        existing = self._tombstones.get(fact_uuid)
        if existing is not None and not (existing.get("reversible", True) and proposal.operation == "permanent_deletion"):
            # #786 (second review F-C): a governed-deleted fact is deleted; re-deleting it would
            # rewrite its tombstone and shrink the recorded lineage. Only the escalation of a
            # reversible pruning to a permanent deletion is a further governed act.
            return "already_deleted"
        if existing is None and self._tombstones and fact_uuid in self._deleted_lineage():
            return "already_deleted"  # a member of a deleted lineage, not its head
        if existing is not None:
            # the escalation of the writer's own deleted head: it touches only that generation's
            # tombstone and lineage, never the memory's live head, so no live head is consulted
            # (#786 v2 replay W7c: consulting it first told a former owner whether its deleted
            # id had been re-created by another scope)
            return None
        head = self._current_fact_by_memory.get(proposal.target_reference)
        if head is not None and head != fact_uuid and not self.fact_eligible_for_writer(head, proposal):
            # #786 (second review F-D): a deletion inside a memory whose live head belongs to a
            # scope the writer may not act on would move that generation's version and
            # lifecycle; it reads as absent exactly as a write onto that head does
            return "fact_not_found"
        return None

    def governed_delete(
        self,
        proposal: policy.Proposal,
        fact_uuid: str,
        derived_refs: tuple[str, ...] = (),
        external_verification: "policy.ExternalVerification | None" = None,
        evidence: "Sequence[EvidenceItem] | None" = None,
    ) -> CommitResult:
        """Delete through the authority gate, leaving a tombstone the substrate cannot.

        ADR-037 step 4b-2, DoD 20: `evidence` joins `external_verification` for
        the same reason Loop 7 added that one. An irreversible deletion at low
        or medium risk resolves to `require_review`, which no longer discharges
        on assertion -- so without this channel the adapter could not perform a
        legitimate deletion at all, only refuse one. Verifier trust remains the
        adapter's evaluator-owned registry; there is no `verifiers=` here.

        GAP-ARCH-04: `permanent_deletion` at high or critical risk resolves to
        `require_external_verification`, which can no longer be discharged by
        assertion. Supply an attestation to perform one. Discovered during Loop 7
        implementation: without this parameter the adapter could not perform a
        critical permanent deletion at all, which would have removed a legitimate
        operation rather than governing it.
        """
        correlation = self._ids.next()
        if evidence:
            from ..core.evidence_qualification import group_by_dependence

            decision = policy.evaluate_with_qualified_evidence(
                proposal,
                group_by_dependence(
                    evidence, verifiers=self._verifier_registry.as_mapping()
                ),
                attestation=external_verification,
            )
        else:
            decision = (
                policy.evaluate(proposal)
                if external_verification is None
                else policy.evaluate_with_external_verification(
                    proposal, external_verification
                )
            )
        # GAP-SEC-03: deletion is the more destructive path and had the weaker
        # guard. Ordered so a refusal names the real problem (LD4): a nonexistent
        # fact must not report a tenant error, and a foreign fact must not report
        # a binding error.
        refusal = self._delete_refusal(proposal, fact_uuid)
        stale = refusal is None and self._is_stale(proposal)
        selected = self._select_action(decision, proposal, blocked_by_stale=stale or refusal is not None)
        committed = refusal is None and selected == proposal.operation
        if refusal is None and stale:
            refusal = "stale_decision"
        # #786: a refused deletion reports no version of a memory the writer may not act on,
        # and a committed one only the version visible to its writer
        before_state = "v0" if refusal is not None else f"v{self.visible_state_version(proposal)}"

        escalation = committed and fact_uuid in self._tombstones
        if committed:
            # #776: deletion belongs to the logical memory -- record the lineage it covers.
            lineage = self._lineage_for_deletion(proposal.target_reference, fact_uuid)
            cached = getattr(self, "_deleted_lineage_cache", None)
            fresh = cached is not None and cached[0] == (
                id(self._tombstones), len(self._tombstones), id(self._fact_memory))
            if escalation:
                # pruning -> permanent deletion of an already deleted head: the recorded
                # generation (its lineage, start and version) is kept; only the mode changes
                # and the content is erased (#786, second review F-C)
                record = self._tombstones[fact_uuid]
                lineage = sorted(set(record.get("deleted_fact_uuids", ())) | set(lineage))
                # reassigned, not mutated in place: the durable maps track changes by key
                self._tombstones[fact_uuid] = {
                    **record,
                    "declared_derived_refs": sorted(set(record.get("declared_derived_refs", ())) | set(derived_refs)),
                    "mode": proposal.operation, "reversible": False, "deleted_fact_uuids": lineage}
            else:
                self._tombstones[fact_uuid] = {
                    "memory_id": proposal.target_reference,
                    "fact_uuid": fact_uuid,
                    "deleted_at": self._clock.now(),
                    "declared_derived_refs": list(derived_refs),
                    "mode": proposal.operation,
                    "reversible": proposal.operation != "permanent_deletion",
                    "deleted_fact_uuids": lineage,
                }
            if fresh:  # extend the index in place instead of rebuilding it per deletion
                cached[1].update(dict.fromkeys((fact_uuid, *lineage), proposal.target_reference))
                self._deleted_lineage_cache = (
                    (id(self._tombstones), len(self._tombstones), id(self._fact_memory)), cached[1])
            # Pruning removes from active recall and keeps the content recoverable;
            # only permanent deletion reaches the substrate's physical delete, and
            # it removes every version in the deleted lineage, not just the head.
            if proposal.operation == "permanent_deletion":
                for ref in lineage:
                    self._substrate.delete_fact(ref)
                for bucket in (self._semantic_slot_index or {}).values():
                    for ref in lineage:
                        bucket.pop(ref, None)
            head_deleted = self._current_fact_by_memory.get(proposal.target_reference) == fact_uuid
            if head_deleted:
                self._current_fact_by_memory.pop(proposal.target_reference, None)
            if not escalation:
                self._state_version[proposal.target_reference] = self._state_version.get(proposal.target_reference, 0) + 1
                # the version this deletion produced, for the owner's reader-stable history view
                self._tombstones[fact_uuid]["state_version"] = self._state_version[proposal.target_reference]
            if head_deleted or escalation:
                # a tombstone recorded before #786 carries no state_version; it reads as 0,
                # as public_deleted_version reads it (Codex review on #836)
                recorded = self._tombstones[fact_uuid].get("state_version")
                deleted_version = recorded if isinstance(recorded, int) and not isinstance(recorded, bool) else 0
                after_state = f"v{deleted_version}"
            else:
                after_state = f"v{self._state_version[proposal.target_reference]}"
            if head_deleted:
                # #786 (P2 gate): a governed head deletion retires the counter; the deletion's
                # own version is recorded in the tombstone and the next generation starts at 0
                self._state_version[proposal.target_reference] = 0
        else:
            after_state = before_state

        receipt_id = self._ids.next()
        receipt = receipts.build_receipt(
            receipt_id=receipt_id,
            proposal=proposal,
            decision=decision,
            selected_action=selected,
            selection_mode=self._selector.mode if selected != receipts.NO_ACTION else "none",
            timestamp=self._clock.now(),
            before_state=before_state,
            after_state=after_state,
        )
        pama_decision = receipts.build_pama_decision(
            proposal, decision, selected, self._selector.mode if selected != receipts.NO_ACTION else None, receipt_id
        )
        event = self._event("memory.delete", proposal.target_reference, correlation, receipt_ref=receipt_id)
        self.events.append(event)
        return CommitResult(
            decision=decision,
            pama_decision=pama_decision,
            receipt=receipt,
            events=[event],
            committed=committed,
            fact_uuid=fact_uuid if committed else None,
            refusal=refusal,
        )

    def undeclared_residue(self, fact_uuid: str) -> list[str]:
        """Substrate remnants referencing a tombstoned fact that were not declared."""
        tombstone = self._tombstones.get(fact_uuid)
        if tombstone is None:
            return []
        declared = set(tombstone["declared_derived_refs"])
        remnants = [
            candidate.uuid
            for candidate in getattr(self._substrate, "all_facts", tuple)()
            if fact_uuid in self._derivation_refs(candidate) and candidate.uuid not in declared
        ]
        return remnants

    def tombstone(self, fact_uuid: str) -> dict | None:
        return self._tombstones.get(fact_uuid)

    # -- accessors for collaborators in later layers (Sprint 4c-2) ------

    def record_event(self, event_type: str, memory_id: str, correlation: str, **extra) -> dict:
        """Build an audit event through `_event` and retain it."""
        event = self._event(event_type, memory_id, correlation, **extra)
        self.events.append(event)
        return event

    def require_generation_for_durable_effects(self, guard) -> None:
        """#816: from here on the clock and the identifier sequence move only when ``guard`` allows
        (the owning runtime's open generation); otherwise the guard raises before anything moves."""

        self._clock.guard = guard

    def mint_id(self) -> str:
        return self._ids.next()

    def now(self) -> str:
        return self._clock.now()

    # -- helpers --------------------------------------------------------

    def _event(self, event_type: str, memory_id: str, correlation: str, **extra) -> dict:
        return receipts.build_audit_event(
            event_id=self._ids.next(),
            event_type=event_type,
            timestamp=self._clock.now(),
            component="governed-adapter",
            memory_id=memory_id,
            correlation_id=correlation,
            **extra,
        )

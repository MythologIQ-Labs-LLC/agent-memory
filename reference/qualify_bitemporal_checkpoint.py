"""Evaluation-only checkpoint membership and declared validity oracle (#833).

Synthetic fixture diagnostics, not a runtime API or a reconstruction of past
state. A checkpoint must be captured at the time of a successful commit and
verified after restart. Logical clocks and observation timestamps cannot stand
in for missing checkpoint membership. The oracle only compares already-given
synthetic fact references; it never retrieves content or grants admission.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable, Mapping


@dataclass(frozen=True)
class Checkpoint:
    generation: int
    substrate_digest: str
    governance_digest: str
    known_refs: frozenset[str]


@dataclass(frozen=True)
class DeclaredWindow:
    valid_from: str | None
    valid_until: str | None
    observed_at: str | None = None


def _instant(raw: str | None) -> datetime | None:
    if raw is None:
        return None
    try:
        value = datetime.fromisoformat(raw)
        return value.astimezone(timezone.utc) if value.tzinfo is not None else None
    except (TypeError, ValueError):
        return None


def evaluate(
    checkpoint: Checkpoint | None,
    windows: Mapping[str, DeclaredWindow],
    valid_at: str,
    *,
    present_fixture_refs: Iterable[str],
) -> dict:
    """Conservative bounded-window oracle over a pre-recorded synthetic cohort.

    No checkpoint means no answer. We require two explicit, timezone-aware
    endpoints for this bounded experiment. Observation time does not determine
    checkpoint membership. Present fixture membership is a required input, not
    evidence of permission; production historical admission is out of scope.
    """
    target = _instant(valid_at)
    out = {"checkpoint_generation": None, "status": "unknown", "matches": [],
           "unknown_validity": [], "authority_effect": "none"}
    if (checkpoint is None or target is None or checkpoint.generation < 1
            or not checkpoint.substrate_digest or not checkpoint.governance_digest):
        return out
    out["checkpoint_generation"] = checkpoint.generation
    for ref in sorted(checkpoint.known_refs.intersection(present_fixture_refs)):
        window = windows.get(ref)
        start = _instant(window.valid_from) if window else None
        end = _instant(window.valid_until) if window else None
        if start is None or end is None or start >= end:
            out["unknown_validity"].append(ref)
        elif start <= target < end:
            out["matches"].append(ref)
    if out["matches"]:
        out["status"] = "matches_with_unknowns" if out["unknown_validity"] else "matches"
    elif not out["unknown_validity"]:
        # No match in this complete, bounded synthetic fixture, not proof of
        # universal absence or a conclusion about canonical truth.
        out["status"] = "no_fixture_match"
    return out


def compare_returned(oracle: Mapping, returned: Iterable[str]) -> dict:
    """Measure set correctness; unknown outcomes are explicitly unscored."""
    if oracle["status"] not in {"matches", "no_fixture_match"}:
        return {"scored": False, "strict_equal": None,
                "unexpected_count": None, "missing_count": None}
    expected, actual = set(oracle["matches"]), set(returned)
    return {"scored": True, "strict_equal": actual == expected,
            "unexpected_count": len(actual - expected),
            "missing_count": len(expected - actual)}


@dataclass(frozen=True)
class CheckpointIdentity:
    """Exact, synthetic known-at cursor supplied from a captured checkpoint."""

    generation: int
    substrate_digest: str
    governance_digest: str


@dataclass(frozen=True)
class _CapturedFixture:
    checkpoint: Checkpoint
    windows: tuple[tuple[str, DeclaredWindow], ...]


class CheckpointCatalog:
    """In-memory qualification catalog of explicit fixture captures.

    The harness records its own successfully committed synthetic references and
    declared windows while the checkpoint exists. It is not a state reader,
    durable historical store, or reconstruction mechanism. A query with an
    unavailable identity stays unknown; no clock lookup or nearest-generation
    fallback is permitted. This diagnostic neither admits nor returns content.
    """

    def __init__(self) -> None:
        self._captures: dict[CheckpointIdentity, _CapturedFixture] = {}
        self._generations: dict[int, CheckpointIdentity] = {}

    def record(
        self,
        checkpoint: Checkpoint,
        windows: Mapping[str, DeclaredWindow],
    ) -> CheckpointIdentity:
        """Pin exact identity, membership and the windows available at capture."""

        identity = CheckpointIdentity(checkpoint.generation, checkpoint.substrate_digest,
                                      checkpoint.governance_digest)
        if (type(identity.generation) is not int or identity.generation < 1
                or not identity.substrate_digest or not identity.governance_digest):
            raise ValueError("fixture checkpoint identity is incomplete")
        pinned = Checkpoint(identity.generation, identity.substrate_digest,
                            identity.governance_digest, frozenset(checkpoint.known_refs))
        # No reference unknown to this checkpoint can acquire a window simply
        # because a later fixture observation exists in the caller's mapping.
        # Missing windows for recorded references remain explicitly unknown.
        capture = _CapturedFixture(
            pinned, tuple((ref, windows[ref]) for ref in sorted(pinned.known_refs) if ref in windows)
        )
        existing = self._generations.get(identity.generation)
        if existing is not None:
            if existing != identity or self._captures[existing] != capture:
                raise ValueError("conflicting capture for fixture generation")
            return identity
        if self._generations and identity.generation < max(self._generations):
            raise ValueError("fixture checkpoints must be captured in generation order")
        self._generations[identity.generation] = identity
        self._captures[identity] = capture
        return identity

    def evaluate_at(
        self,
        known_at: CheckpointIdentity | None,
        valid_at: str,
        *,
        present_fixture_refs: Iterable[str],
    ) -> dict:
        """Evaluate only the requested capture; unresolved identity is unknown."""

        capture = self._captures.get(known_at) if known_at is not None else None
        if capture is None:
            return evaluate(None, {}, valid_at, present_fixture_refs=present_fixture_refs)
        return evaluate(capture.checkpoint, dict(capture.windows), valid_at,
                        present_fixture_refs=present_fixture_refs)

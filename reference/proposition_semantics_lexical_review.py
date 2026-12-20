"""#597 independent, bounded lexical evidence for human semantic adjudication.

No runtime import, accepted-gold mutation, contextual synonym acceptance, or
aggregate semantic score. WordNet is a review cue, not a semantic oracle.
"""
from __future__ import annotations

import hashlib
import re
import tarfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Mapping, Sequence

try:
    from . import proposition_semantics_canonical_evaluator as canonical
except ImportError:  # direct invocation from reference/
    import proposition_semantics_canonical_evaluator as canonical

RUBRIC_VERSION = "597-independent-lexical-review-v1"
WORDNET_SOURCE = "https://wordnetcode.princeton.edu/3.0/WordNet-3.0.tar.gz"
WORDNET_SHA256 = "640db279c949a88f61f851dd54ebbb22d003f8b90b85267042ef85a3781d3a52"
_WORDNET_NAMES = ("noun", "verb", "adj", "adv")
# Subset: single-token detachment only. WordNet Morphy documentation:
# https://wordnet.princeton.edu/documentation/morphy7wn
_DETACH = {
    "noun": (("s", ""), ("ses", "s"), ("xes", "x"), ("zes", "z"),
             ("ches", "ch"), ("shes", "sh"), ("men", "man"), ("ies", "y")),
    "verb": (("s", ""), ("ies", "y"), ("es", "e"), ("es", ""),
             ("ed", "e"), ("ed", ""), ("ing", "e"), ("ing", "")),
    "adj": (("er", ""), ("est", ""), ("er", "e"), ("est", "e")),
    "adv": (),
}
# Preserve value case, punctuation, digits, and internal spacing. A lexical
# cue is restricted to whole ordinary lowercase labels, not tokenwise matches.
_LEXICAL_LABEL = re.compile(r"[a-z]+(?: [a-z]+)*")
_REQUEST_CUE = re.compile(
    r"(?:^|[;:.!?]\s*|,\s+)(?:please\b|(?:can|could|would|will|do)\s+you\b|"
    r"(?:what|which|how|why|who|where|when)\b)", re.IGNORECASE)
_STRUCTURAL_FLAGS = frozenset({
    "malformed_property_candidate", "value_prefix_consumed_as_property_candidate",
    "value_truncation_candidate", "value_bleed_candidate",
    "request_bleed_review_candidate", "value_reordering_candidate",
    "polarity_review_required", "entity_semantics_unresolved",
})


class WordNetEvidence:
    """Read only exact index offsets and exception forms from a pinned archive."""

    def __init__(self, archive_path: str | Path):
        archive_path = Path(archive_path)
        with archive_path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest != WORDNET_SHA256:
            raise ValueError("unverified WordNet 3.0 archive SHA-256")
        self.senses: dict[str, dict[str, set[str]]] = defaultdict(dict)
        self.exceptions: dict[str, dict[str, set[str]]] = defaultdict(dict)
        with tarfile.open(archive_path, "r:gz") as archive:
            for pos in _WORDNET_NAMES:
                for kind, filename in (("index", f"index.{pos}"), ("exception", f"{pos}.exc")):
                    member = archive.getmember(f"WordNet-3.0/dict/{filename}")
                    if not member.isfile():
                        raise ValueError(f"invalid WordNet member: {filename}")
                    stream = archive.extractfile(member)
                    if stream is None:
                        raise ValueError(f"missing WordNet member: {filename}")
                    with stream:
                        for line in stream:
                            if not line.strip() or line.startswith(b" "):
                                continue
                            fields = line.decode("ascii").split()
                            if kind == "index":
                                lemma, _, count, pointers = fields[:4]
                                start = 6 + int(pointers)
                                offsets = fields[start:]
                                if len(offsets) != int(count):
                                    raise ValueError(f"invalid WordNet index row: {filename}")
                                self.senses[lemma][pos] = {f"{pos}:{offset}" for offset in offsets}
                            else:
                                self.exceptions[fields[0]].setdefault(pos, set()).update(fields[1:])

    def exact(self, lemma: str) -> set[str]:
        return set().union(*self.senses.get(lemma, {}).values())

    def roots(self, lemma: str) -> set[tuple[str, str]]:
        """Return dictionary-attested potential roots; not a word form validator."""
        out: set[tuple[str, str]] = set()
        for pos in _WORDNET_NAMES:
            candidates = set(self.exceptions.get(lemma, {}).get(pos, set()))
            if "_" not in lemma:
                candidates.add(lemma)
                for suffix, replacement in _DETACH[pos]:
                    if lemma.endswith(suffix) and len(lemma) > len(suffix):
                        candidates.add(lemma[:-len(suffix)] + replacement)
            else:
                candidates.add(lemma)
            out.update((pos, root) for root in candidates if pos in self.senses.get(root, {}))
        return out

    def compare(self, gold: str, predicted: str, field: str) -> dict[str, Any]:
        if field not in {"property", "value"}:
            raise ValueError(f"unsupported lexical field: {field}")
        normalizer = canonical._canonical_property if field == "property" else canonical._text
        lhs, rhs = normalizer(gold), normalizer(predicted)
        if lhs == rhs:
            return {"category": "representation_equal"}
        if not (_LEXICAL_LABEL.fullmatch(lhs) and _LEXICAL_LABEL.fullmatch(rhs)):
            return {"category": "outside_lexical_scope"}
        left, right = lhs.replace(" ", "_"), rhs.replace(" ", "_")
        a, b = self.exact(left), self.exact(right)
        shared = a & b
        ra, rb = self.roots(left), self.roots(right)
        common_roots = ra & rb
        evidence: dict[str, Any] = {
            "gold_exact_sense_count": len(a), "predicted_exact_sense_count": len(b),
            "shared_exact_senses": sorted(shared),
            "shared_dictionary_roots": [list(pair) for pair in sorted(common_roots)],
        }
        # If both cues exist, surface both; prioritise morphology because
        # inflection can carry cardinality, tense, or comparative meaning.
        if common_roots:
            category = "morphology_review"
        elif len(a) == len(b) == 1 and shared:
            category = "unique_whole_label_synset_review"
        elif shared:
            category = "ambiguous_whole_label_synset_review"
        else:
            category = "no_shared_whole_label_evidence"
        return {"category": category, **evidence}


def evaluate(gold_items: Sequence[Mapping[str, Any]],
             predictions: Mapping[str, Mapping[str, Any]],
             lexicon: WordNetEvidence) -> dict[str, Any]:
    """Attach lexical review evidence while preserving the existing report."""
    prior = canonical.evaluate(gold_items, predictions)
    principal_by_id = {str(item["item_id"]): item for item in gold_items}
    review_rows: list[dict[str, Any]] = []
    for row in prior["items"]:
        item_id = row["item_id"]
        review: dict[str, Any] = {"item_id": item_id, "field_evidence": {}}
        if row["predicted_status"] != "known" or row["gold_status"] != "known":
            category = "not_known_known"
        elif "malformed_prediction_triple" in row["diagnostics"]:
            category = "structural_or_scope_review"
        else:
            gold = principal_by_id[item_id]
            principal = gold["propositions"][gold["principal"]]
            pred = predictions[item_id]
            reasons = set(row["diagnostics"]) & _STRUCTURAL_FLAGS
            old_value, new_value = principal["value"], pred["value"]
            # Independent extra request-boundary marker: only an increase in
            # observed cues; quotes and literal titles remain review evidence.
            if (new_value.count("?") > old_value.count("?") or
                    len(_REQUEST_CUE.findall(new_value)) > len(_REQUEST_CUE.findall(old_value))):
                reasons.add("added_question_or_request_marker_review")
            if reasons:
                category = "structural_or_scope_review"
                review["structural_review_reasons"] = sorted(reasons)
            elif row["canonical_match"]:
                category = "representation_only"
            else:
                review["field_evidence"] = {
                    field: lexicon.compare(principal[field], pred[field], field)
                    for field in ("property", "value")
                }
                category = "lexical_review_required"
        review_rows.append({**review, "category": category, "semantic_equivalence": None})
    return {
        "rubric_version": RUBRIC_VERSION,
        "wordnet_source": WORDNET_SOURCE,
        "wordnet_sha256": WORDNET_SHA256,
        "canonical_report": prior,
        "semantic_equivalence_conformance": {
            "score": None,
            "status": "blocked_on_independent_contextual_adjudication",
            "lexical_evidence_is_not_semantic_acceptance": True,
        },
        "review_category_counts": dict(sorted(Counter(r["category"] for r in review_rows).items())),
        "review_items": review_rows,
    }

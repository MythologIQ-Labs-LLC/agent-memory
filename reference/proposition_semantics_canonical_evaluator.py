"""Conservative, reviewable #597 label-conformance diagnostic.

This evaluator is deliberately independent of the runtime and the frozen #594
scorer. See canonical-conformance-rubric-597-v1.md. It proves bounded
representation equivalence only; lexical-semantic resolution requires review.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from typing import Any, Mapping, Sequence

RUBRIC_VERSION = "597-canonical-v1"
STATUSES = frozenset({"known", "ambiguous", "unknown"})
FIELDS = ("entity", "property", "value")
_FIRST_PERSON = frozenset({"i", "me", "myself", "speaker", "user", "the user"})
_ASCII_LABEL = re.compile(r"[A-Za-z]+(?:[ _\t]+[A-Za-z]+)*")
_TOKENS = re.compile(r"\w+|[^\w\s]", re.UNICODE)
_NUMERIC_LABEL = re.compile(r"[0-9]+(?:[.,][0-9]+)*")
_MALFORMED_SINGLETONS = frozenset({
    "a", "an", "the", "my", "your", "his", "her", "its", "our", "their",
    "this", "that", "these", "those", "to", "in", "on", "at", "of", "for",
    "with", "from", "and", "or", "but", "not", "no",
    "one", "two", "three", "four", "five", "six", "seven", "eight",
    "nine", "ten", "eleven", "twelve", "zero",
})
_REQUEST_STARTS = (("please",), ("can", "you"), ("could", "you"),
                   ("would", "you"), ("will", "you"), ("do", "you"),
                   ("what",), ("which",), ("how",), ("why",))
_REQUEST_DELIMITERS = frozenset({",", ";", ":", ".", "?", "!"})


def _text(value: str) -> str:
    # NFC is Unicode canonical, not compatibility, equivalence. No deletion
    # or internal whitespace collapse for values (or named entities).
    return unicodedata.normalize("NFC", value).strip()


def _canonical_entity(value: str) -> str:
    text = _text(value)
    # This is the existing annotation convention for standalone first person,
    # not a general entity alias or a transformation of possessive labels.
    return "user" if text.lower() in _FIRST_PERSON else text


def _canonical_property(value: str) -> str:
    text = _text(value)
    # The annotation rubric requires lower-case lexical English properties.
    # Preserve punctuation, non-ASCII spelling and identifiers outside this
    # explicit plain-ASCII label grammar. No stemming or synonym dictionary.
    if _ASCII_LABEL.fullmatch(text):
        return " ".join(re.split(r"[ _\t]+", text.lower()))
    return text


def _triple(record: Mapping[str, Any]) -> tuple[str, str, str] | None:
    out = tuple(record.get(key) for key in FIELDS)
    if not all(isinstance(value, str) and bool(_text(value)) for value in out):
        return None
    return out  # type: ignore[return-value]


def _canonical(triple: tuple[str, str, str]) -> tuple[str, str, str]:
    entity, prop, value = triple
    return _canonical_entity(entity), _canonical_property(prop), _text(value)


def _malformed_property_candidate(prop: str) -> bool:
    key = _canonical_property(prop)
    return key in _MALFORMED_SINGLETONS or bool(_NUMERIC_LABEL.fullmatch(key))


def _visible_form_candidates(word: str) -> set[str]:
    """Mechanical suffix possibilities for review, not accepted lemmas."""
    candidates = {word}
    if len(word) >= 4 and word.endswith("s") and not word.endswith("ss"):
        candidates.add(word[:-1])
    if len(word) >= 5 and word.endswith("es"):
        candidates.add(word[:-2])
    if len(word) >= 5 and word.endswith("ies"):
        candidates.add(word[:-3] + "y")
    for suffix in ("ed", "ing"):
        if len(word) >= len(suffix) + 3 and word.endswith(suffix):
            base = word[:-len(suffix)]
            candidates.update({base, base + "e"})
    if len(word) >= 4 and word.endswith("e"):
        candidates.add(word[:-1])
    return candidates


def _morphology_review_candidate(left: str, right: str) -> bool:
    if not (_ASCII_LABEL.fullmatch(left) and _ASCII_LABEL.fullmatch(right)):
        return False
    lhs, rhs = _canonical_property(left).split(), _canonical_property(right).split()
    if len(lhs) != len(rhs):
        return False
    differences = [(a, b) for a, b in zip(lhs, rhs) if a != b]
    return len(differences) == 1 and bool(
        _visible_form_candidates(differences[0][0]) & _visible_form_candidates(differences[0][1]))


def _tokens(value: str) -> tuple[str, ...]:
    # Ordered punctuation-bearing tokens; used only for mismatch diagnostics.
    return tuple(_TOKENS.findall(_text(value)))


def _is_proper_contiguous_segment(short: tuple[str, ...], long: tuple[str, ...]) -> bool:
    return bool(short) and len(short) < len(long) and any(
        long[offset:offset + len(short)] == short for offset in range(len(long) - len(short) + 1))


def _request_suffix_candidate(suffix: tuple[str, ...]) -> bool:
    start = 0
    while start < len(suffix) and suffix[start] in _REQUEST_DELIMITERS:
        start += 1
    tail = tuple(token.lower() for token in suffix[start:])
    return any(tail[:len(marker)] == marker and len(tail) > len(marker) for marker in _REQUEST_STARTS)


def _classify(expected: tuple[str, str, str], actual: tuple[str, str, str],
              *, polarity: str | None) -> tuple[bool, bool, list[str]]:
    literal = expected == actual
    gold_entity, gold_property, gold_value = _canonical(expected)
    pred_entity, pred_property, pred_value = _canonical(actual)
    canonical = (gold_entity, gold_property, gold_value) == (pred_entity, pred_property, pred_value)
    diagnostics: list[str] = []
    if canonical and not literal:
        diagnostics.append("representation_equivalence_only")
    if polarity not in {None, "affirmed"}:
        diagnostics.append("polarity_review_required")
    if pred_entity != gold_entity:
        diagnostics.append("entity_semantics_unresolved")
    if pred_property != gold_property:
        if _malformed_property_candidate(actual[1]):
            diagnostics.append("malformed_property_candidate")
        elif _morphology_review_candidate(actual[1], expected[1]):
            diagnostics.append("property_morphology_review_candidate")
        else:
            diagnostics.append("property_semantics_unresolved")

    if pred_value != gold_value:
        old, new = _tokens(expected[2]), _tokens(actual[2])
        shifted = _tokens(actual[1])
        if pred_property != gold_property and shifted and old == shifted + new:
            diagnostics.append("value_prefix_consumed_as_property_candidate")
        if _is_proper_contiguous_segment(new, old):
            diagnostics.append("value_truncation_candidate")
        elif _is_proper_contiguous_segment(old, new):
            diagnostics.append("value_bleed_candidate")
            if new[:len(old)] == old and _request_suffix_candidate(new[len(old):]):
                diagnostics.append("request_bleed_review_candidate")
        elif new != old and Counter(new) == Counter(old):
            diagnostics.append("value_reordering_candidate")
        else:
            diagnostics.append("value_semantics_unresolved")
    return literal, canonical, diagnostics


def _ratio(n: int, d: int) -> float | None:
    return round(n / d, 6) if d else None


def evaluate(gold_items: Sequence[Mapping[str, Any]],
             predictions: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Report literal, representation, and review diagnostics separately.

    The denominator includes observed false-known predictions. Missing
    predictions remain visible and are not converted to unknown or scored.
    Non-known gold status is never accepted as a proposition match.
    """
    counts: Counter[str] = Counter()
    items: list[dict[str, Any]] = []
    missing: list[str] = []
    seen: set[str] = set()
    for gold in gold_items:
        item_id = str(gold["item_id"])
        if item_id in seen:
            raise ValueError(f"duplicate gold item id: {item_id}")
        seen.add(item_id)
        gold_status = gold.get("status")
        if gold_status not in STATUSES:
            raise ValueError(f"invalid gold status: {item_id}")
        principal = None
        if gold_status == "known":
            index = gold.get("principal")
            propositions = gold.get("propositions")
            if (not isinstance(index, int) or isinstance(index, bool) or index < 0
                    or not isinstance(propositions, (list, tuple)) or index >= len(propositions)
                    or not isinstance(propositions[index], Mapping)):
                raise ValueError(f"invalid gold known principal: {item_id}")
            principal = propositions[index]
            if _triple(principal) is None:
                raise ValueError(f"invalid gold known triple: {item_id}")

        prediction = predictions.get(item_id)
        if prediction is None:
            missing.append(item_id)
            continue
        predicted_status = prediction.get("status")
        if predicted_status not in STATUSES:
            raise ValueError(f"invalid prediction status: {item_id}")
        diagnostics: list[str] = []
        literal, canonical = False, False
        if predicted_status == "known":
            counts["observed_predicted_known"] += 1
            if gold_status != "known":
                diagnostics.append("false_known")
            else:
                counts["known_known_pairs"] += 1
                actual = _triple(prediction)
                if actual is None:
                    diagnostics.append("malformed_prediction_triple")
                else:
                    assert principal is not None
                    expected = _triple(principal)
                    assert expected is not None
                    literal, canonical, diagnostics = _classify(expected, actual, polarity=principal.get("polarity"))
        elif gold_status == "known":
            diagnostics.append("known_not_predicted_known")
        counts["literal_match_count"] += literal
        counts["canonical_match_count"] += canonical
        items.append({"item_id": item_id, "gold_status": gold_status, "predicted_status": predicted_status,
                      "literal_match": literal, "canonical_match": canonical, "diagnostics": diagnostics})
    by_diagnostic = Counter(flag for item in items for flag in item["diagnostics"])
    known, pairs = counts["observed_predicted_known"], counts["known_known_pairs"]
    literal, canonical = counts["literal_match_count"], counts["canonical_match_count"]
    return {
        "rubric_version": RUBRIC_VERSION,
        "aggregate_score": "not_defined",
        "items_evaluated": len(items),
        "missing_predictions": missing,
        "observed_predicted_known": known,
        "known_known_pairs": pairs,
        "literal_match_count": literal,
        "canonical_match_count": canonical,
        "literal_precision_among_observed_predicted_known": _ratio(literal, known),
        "canonical_representation_precision_among_observed_predicted_known": _ratio(canonical, known),
        "literal_match_rate_among_known_known": _ratio(literal, pairs),
        "canonical_representation_match_rate_among_known_known": _ratio(canonical, pairs),
        "semantic_equivalence_conformance": {
            "score": None,
            "status": "requires_reviewed_semantic_equivalence_evidence",
            "canonical_matches_are_representation_only": True,
        },
        "diagnostic_counts": dict(sorted(by_diagnostic.items())),
        "items": items,
    }

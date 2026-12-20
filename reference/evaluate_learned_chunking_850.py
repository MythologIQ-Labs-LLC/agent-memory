"""Preregistered learned semantic boundary comparison for #850; embeddings never rank queries."""
from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import asdict
import hashlib
from importlib.metadata import version
import json
import math
from pathlib import Path
from time import perf_counter

import evaluate_rag_chunking_850 as C
from agentmem_ref.runtime.ranking_policy import admitted_set_bm25
from agentmem_ref.runtime import representation_onnx as R

THRESHOLD = 0.30
EXPECTED_CONFIG = "sha256:7447705443160d1ae7c1de49902b786bd3f578d06e7125c05dabaed52dd31aee"
STRATEGY = "learned_semantic_minilm"
CONTROLS = ("fixed_overlap", "hierarchical_table_aware")


def source_units(text):
    span = C.trim(text, 0, len(text))
    return [
        piece for p in C.paragraphs(text, span) for sentence in C.sentences(text, p)
        for piece in ([sentence] if C.words_in(text, sentence) <= C.MAX_CHUNK else C.windows(text, sentence, C.MAX_CHUNK, C.MAX_CHUNK))
    ]


def normalized_dot(left, right):
    if not left or len(left) != len(right):
        raise ValueError("incompatible vectors")
    value = sum(float(a) * float(b) for a, b in zip(left, right))
    if not math.isfinite(value):
        raise ValueError("non-finite embedding similarity")
    return value


def segment(doc, text, spans, vectors):
    if len(spans) != len(vectors):
        raise ValueError("unit embedding count mismatch")
    chunks = []
    group = []
    counts = {"embedding_units": len(spans), "semantic_boundaries": 0, "budget_boundaries": 0, "both_boundaries": 0}
    for i, span in enumerate(spans):
        if C.words_in(text, span) > C.MAX_CHUNK:
            raise ValueError("overlong segmentation unit")
        if group:
            # Both independently evaluated, including when the budget already forces a cut.
            semantic = normalized_dot(vectors[i - 1], vectors[i]) < THRESHOLD
            budget = C.Chunk(doc, text, tuple(group) + (span,)).words > C.MAX_CHUNK
            counts["semantic_boundaries"] += semantic
            counts["budget_boundaries"] += budget
            counts["both_boundaries"] += semantic and budget
            if semantic or budget:
                chunks.append(C.Chunk(doc, text, tuple(group)))
                group = []
        group.append(span)
    if group:
        chunks.append(C.Chunk(doc, text, tuple(group)))
    return chunks, counts


def prereq_versions():
    requirements = Path(__file__).parent / "requirements-semantic.txt"
    found = {}
    for line in requirements.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        name, expected = line.split("==")
        found[name] = version(name)
        if found[name] != expected:
            raise ValueError(f"semantic dependency mismatch: {name}")
    return found


def timed_index(docs, strategy, provider=None):
    parse_seconds = embed_seconds = segment_seconds = 0.0
    totals = defaultdict(int)
    by_doc = {}
    if strategy == STRATEGY:
        for doc, text in sorted(docs.items()):
            start = perf_counter()
            spans = source_units(text)
            parse_seconds += perf_counter() - start
            start = perf_counter()
            vectors = [provider.embed(text[a:b]) for a, b in spans]
            embed_seconds += perf_counter() - start
            if any(len(v) != R.DIMENSIONS for v in vectors):
                raise ValueError("embedding dimension mismatch")
            start = perf_counter()
            chunks, counts = segment(doc, text, spans, vectors)
            segment_seconds += perf_counter() - start
            by_doc[doc] = chunks
            for k, v in counts.items():
                totals[k] += v
    else:
        start = perf_counter()
        by_doc = {doc: C.chunk_document(doc, text, strategy) for doc, text in sorted(docs.items())}
        parse_seconds = perf_counter() - start
    start = perf_counter()
    chunks = {f"{doc}:{i:05d}": c for doc, cc in by_doc.items() for i, c in enumerate(cc)}
    texts = {i: c.rendered for i, c in chunks.items()}
    sizes = {i: c.words for i, c in chunks.items()}
    index_seconds = perf_counter() - start
    if any(n > C.MAX_CHUNK for n in sizes.values()):
        raise ValueError("chunk budget violated")
    return chunks, texts, sizes, dict(totals), {
        "source_parse_seconds": parse_seconds if strategy == STRATEGY else None,
        "control_parse_and_segment_seconds": parse_seconds if strategy != STRATEGY else None,
        "embedding_seconds": embed_seconds if strategy == STRATEGY else 0.0,
        "boundary_packing_seconds": segment_seconds if strategy == STRATEGY else None,
        "in_memory_chunk_index_seconds": index_seconds,
    }


def retrieve_indexed(texts, sizes, query):
    # Exact body-BM25 route/positive filter and budget from frozen C.retrieve;
    # cached rendered text here deliberately separates ingestion and query costs.
    scores = admitted_set_bm25(query, texts)
    ranked = sorted((i for i, v in scores.items() if v > 0), key=lambda i: (-scores[i], i))
    remaining = C.CONTEXT
    out = []
    for i in ranked:
        if len(out) == C.MAX_RETURNED:
            break
        if sizes[i] > remaining:
            continue
        out.append(i)
        remaining -= sizes[i]
    return out


def run(profile, previous, provider):
    docs = {d["id"]: d["markdown"] for d in profile["documents"]}
    output, timing = {}, {}
    for strategy in (*CONTROLS, STRATEGY):
        chunks, texts, sizes, counts, measures = timed_index(docs, strategy, provider)
        rows, by_family = [], defaultdict(list)
        durations = []
        for q in profile["queries"]:
            start = perf_counter()
            returned = retrieve_indexed(texts, sizes, q["text"])
            durations.append(perf_counter() - start)
            if returned != C.retrieve(chunks, q["text"], strategy):
                raise ValueError("indexed retrieval diverged from frozen route")
            gold = C.gold_groups(docs, q["required_evidence_groups"])
            row = {"query_id": q["id"], "family": q["family"], **C.score_query(chunks, returned, gold)}
            if row["context_words"] > C.CONTEXT or len(returned) > C.MAX_RETURNED:
                raise ValueError("context budget violated")
            rows.append(row)
            by_family[q["family"]].append(row)
        scored = {
            "budgeted_comparison": True,
            "indexed_chunks": len(chunks),
            "indexed_words": sum(sizes.values()),
            "table_integrity": C.integrity(chunks, docs),
            "aggregate": C.summary(rows),
            "families": {k: C.summary(v) for k, v in sorted(by_family.items())},
            "rows": rows,
        }
        if strategy in CONTROLS:
            if scored != previous["strategies"][strategy]:
                raise ValueError("frozen original control diverged")
        else:
            scored["boundary_counts"] = counts
        output[strategy] = scored
        timing[strategy] = {
            **measures,
            "query_count": len(durations),
            "query_bm25_total_seconds": sum(durations),
            "query_bm25_mean_seconds": sum(durations) / len(durations),
            "query_bm25_max_seconds": max(durations),
        }
    return output, timing


def write(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    repo = Path(__file__).parent.parent
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--timing", type=Path, required=True)
    args = parser.parse_args()
    raw = (repo / "reference/fixtures/850-chunking/profile-v1.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != C.PROFILE_SHA:
        raise ValueError("frozen profile digest mismatch")
    previous_raw = (repo / "reports/validation/850-chunking-20261219/results.json").read_bytes()
    previous_hash = hashlib.sha256(previous_raw).hexdigest()
    if previous_hash != "65dee97ca975ca83aa6ef76b189981d2dd7163900bddd6d9069797bf50415dcd":
        raise ValueError("previous score identity mismatch")
    deps = prereq_versions()
    start = perf_counter()
    files = R.verify_model_dir(args.model_dir)
    verified = perf_counter() - start
    start = perf_counter()
    provider = R.OnnxSentenceEmbeddingProvider(args.model_dir)
    init = perf_counter() - start
    if provider.spec.config_digest != EXPECTED_CONFIG:
        raise ValueError("representation identity mismatch")
    scored, timing = run(json.loads(raw), json.loads(previous_raw), provider)
    write(args.output, {
        "fixture_sha256": C.PROFILE_SHA,
        "previous_result_sha256": previous_hash,
        "representation": asdict(provider.spec),
        "model_revision": R.MODEL_REVISION,
        "verified_files": files,
        "semantic_dependencies": deps,
        "boundary_similarity_floor": THRESHOLD,
        "same_frozen_body_bm25_controls": True,
        "learned_embedding_query_ranking": False,
        "strategies": scored,
    })
    write(args.timing, {
        "not_production_benchmark": True,
        "cost_unit": "nonexclusive local perf_counter wall seconds",
        "model_file_verify_seconds": verified,
        "model_provider_init_including_reverification_seconds": init,
        "strategies": timing,
    })


if __name__ == "__main__":
    main()

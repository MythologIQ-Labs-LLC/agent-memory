# #850 pinned learned-semantic boundary qualification

**Decision: retain hierarchical/table-aware chunking with body BM25 as the candidate for further qualification.** The frozen MiniLM boundary-only alternative did not improve the governing retrieval metrics or preserve table evidence. This is a comparative result from one parameter choice and synthetic profile, not evidence against learned semantic retrieval or learned chunking generally.

## Identity and repeatability

- Main source: `02204983b9889bdecde46cd4aead370b2e0712b9`. Protected runtime tree: `159cfdad96259153940377dbcd84b7d47a6987a6`, unchanged; no runtime, workflow, publication register or frozen v7 edits.
- Frozen profile/source-span gold: `e7260c263048a856c27f7878c806ec1995fe4a3c`, fixture SHA-256 `818003d089c16d9cddba951cb5bf517bc373ccaad2c2f7720efe4d17a1c2bb8e`. Eight synthetic authored Markdown documents, 18 queries, including six table tasks. Original comparison [results](../850-chunking-20261219/README.md), SHA-256 `65dee97ca975ca83aa6ef76b189981d2dd7163900bddd6d9069797bf50415dcd`.
- Secondary lane [protocol](../../../reference/fixtures/850-chunking/LEARNED_SEMANTIC_PROTOCOL.md) committed *before* implementing or scoring this lane at `eb7a6c6f03fde704617043923789ae41ac4c5d45`; protocol SHA-256 `539d7363ef32550a0d8168efff69e272cea1786ac36e8e1f6e12ae2c5e4f83a7`. Exact executed [comparator](../../../reference/evaluate_learned_chunking_850.py) and [tests](../../../reference/tests/test_850_learned_chunking.py): `5f50e0bd0f2e3be8df389b4c4cb1a0123b09f6e4`. The alternative embeds each source unit once using the repository-pinned model and splits at adjacent cosine below 0.30 or when adding the unit exceeds 50 words. The existing repository semantic-route similarity threshold provided 0.30; it is not a proven segmentation threshold. No threshold sweeps or gold-based tuning. Unit parsing uses paragraph/line/sentence boundaries and splits long units as specified in the protocol; plain table fragments have no special handling.
- Model: repository-pinned sentence-transformers/multi-qa-MiniLM-L6-cos-v1; full revision `b207367332321f8e44f96e224ef15bc607f4dbf0`; onnx-mean-l2-f32/1.0.0, dimension 384. Config digest `sha256:7447705443160d1ae7c1de49902b786bd3f578d06e7125c05dabaed52dd31aee`. All six model files verified against existing manifest, including the 90,405,214-byte ONNX payload SHA-256 `826501e8460f6e1a83fa30a9b173f051100abda5559e1352efc0e3fe3136afc2`; see [results.json](results.json) for exact SHA list.
- Exact semantic requirements installed into an isolated dependency target: onnxruntime 1.30.0, tokenizers 0.23.2, numpy 2.4.6, protobuf 7.36.2, flatbuffers 25.12.19, packaging 26.3. No main runtime dependency changes. Local CPU-only provider. No paid inference, no CI.
- All five [new unit tests](unit-tests.log) passed, as well as all eight [existing pinned provider tests](provider-golden-tests.log), with required actual model availability, including golden vectors and top-k order. Comparative runs with different hash seeds (1, 4242) were byte-identical, and both re-executed controls equal their immutable previous result objects. Deterministic [results.json](results.json) SHA-256 `ad80cb090a131f2912427ddaafc417fe4f1a2940cbc06221903953908e45fd30`.

## Same-budget comparative result

Every measured lane uses identical limits (50 whitespace words/chunk, 120 context words, maximum three returned chunks) and unchanged body BM25 ranking over a pre-admitted synthetic set. Only the new lane's ingestion boundaries use learned embeddings; queries do not use embedding similarity. A required gold group must appear together in one returned chunk; precision measures the macro fraction of returned chunks containing a complete required group. Rows labelled prior are original immutable measurements, not newly timed controls.

| Strategy | Group recall | Answer-bearing chunk precision | Complete queries | Tables | Rank-one group recall | Indexed chunks / words | Mean returned words |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Fixed overlap (re-executed) | 0.4444 | 0.1759 | 8/18 | 0/6 | 0.3056 | 35 / 1544 | 112.28 |
| Recursive (prior) | 0.6111 | 0.2222 | 11/18 | 0/6 | 0.4167 | 35 / 1220 | 103.61 |
| Lexical-cohesion proxy (prior) | 0.3611 | 0.1296 | 6/18 | 0/6 | 0.0556 | 142 / 1220 | 23.83 |
| Hierarchical/table-aware + body BM25 (re-executed) | 1.0000 | 0.3611 | 18/18 | 6/6 | 0.8611 | 39 / 1461 | 108.67 |
| Hierarchical + heading-first navigation (prior) | 0.8333 | 0.2778 | 15/18 | 6/6 | 0.2778 | 39 / 1461 | 107.72 |
| Learned MiniLM boundary segmentation | 0.4444 | 0.1667 | 8/18 | 0/6 | 0.1944 | 95 / 1220 | 42.44 |

MiniLM generated 86 similarity-triggered and one budget-triggered boundary over 147 embedded source units. The 95 indexed chunks contain every source word without duplication; the fixed three-chunk return limit admits only 42.44 words on average. This matters when interpreting the result: identical ceilings do not imply identical context utilization. All 28 table rows were intact, but none carried its header, so no table query had a complete same-chunk source evidence group. The hierarchy retained all 28 rows with headers and zero partial rows. The learned lane outscored the earlier lexical-cohesion heuristic on recall and precision but failed to beat hierarchy or meet table acceptance. Comparing a learned-boundary+table-preservation hybrid, different boundary thresholds or semantic query ranking would be a *new* separately frozen experiment; this result does not justify post-hoc tuning on these 18 queries.

## Measured cost

Nonexclusive local wall-clock ranges from two hash-seeded runs (not production-scale latency or resource benchmarks); no persistent vector index and no query embedding computation. Local model verification 65.50–80.57 ms, provider initialization including re-verification 439.74–799.03 ms; first-time download is not included. Four columns in milliseconds except as labelled.

| Stage | Fixed overlap | Hierarchy/table-aware | MiniLM boundary |
| --- | ---: | ---: | ---: |
| Source parse + control segmentation | 0.32–0.39 | 0.87–1.30 | — |
| Source parse (separate lane) | — | — | 0.68–0.95 |
| Embeddings | 0 | 0 | 890.62–953.91 |
| Boundary packing | — | — | 4.52–5.38 |
| In-memory lexical chunk index build | 0.110–0.116 | 0.113–0.116 | 0.206–0.226 |
| 18 BM25 queries total | 9.75–11.52 | 9.81–10.38 | 9.76–10.47 |
| Mean BM25 query | 0.541–0.640 | 0.545–0.576 | 0.542–0.582 |

Raw timings: [seed 1](timing-1.json), [seed 4242](timing-4242.json). Provider startup, embedding and segmentation are ingestion-side costs, not query latency. Timings exclude evaluator/gold scoring, and concurrent local workloads may affect results. These tiny-corpus numbers do not characterize throughput, persistence, memory, tail latency, or real-scale vector index cost.

## Residual gates

The earlier synthetic hierarchy recommendation now has an actual repository-pinned learned boundary comparator, under the unchanged original synthetic profile. Do not close #850: no agentic LLM, multimodal image/OCR/audio, external real-document corpus, production RAG ingestion, or scale qualification has been executed. This evidence does not establish a deployment default, a general model-ranking conclusion, or runtime authority effect. Retain the frozen evidence and run future independent profiles rather than tuning on this one.

## Reproduce

Use the exact comparator revision and main's pinned semantic requirements in an isolated environment. Fetch only the pinned manifest through the existing provider, then require the actual model for provider tests:

```sh
export PYTHONPATH=reference
export AGENT_MEMORY_REPRESENTATION_DIR=/path/to/verified-model
python -m agentmem_ref.runtime.representation_onnx fetch --dir "$AGENT_MEMORY_REPRESENTATION_DIR"
AGENT_MEMORY_REQUIRE_REPRESENTATION=1 python -m unittest discover -s reference/tests -p 'test_representation_onnx.py' -v
python -m unittest discover -s reference/tests -p 'test_850_learned_chunking.py' -v
for seed in 1 4242; do
  PYTHONHASHSEED="$seed" python reference/evaluate_learned_chunking_850.py --model-dir "$AGENT_MEMORY_REPRESENTATION_DIR" --output "/tmp/850-score-$seed.json" --timing "/tmp/850-timing-$seed.json"
done
cmp /tmp/850-score-1.json /tmp/850-score-4242.json
sha256sum /tmp/850-score-1.json
```

No runtime change or CI invocation is necessary for this standalone qualification.

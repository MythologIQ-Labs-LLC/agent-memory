# #851 independent ANN index microbenchmark (evaluation only)

Disposition: **partial, keep #851 OPEN**. Prioritize IVFFlat as a follow-up candidate on this synthetic profile; HNSW also passed its pre-frozen threshold. No production index selection or baseline transition is authorized by these measurements.

## Provenance and scope

Source/profile frozen remotely in commit `109883e040d97d450ea772130c6ef04a96d472f9` on exact main parent `02204983b9889bdecde46cd4aead370b2e0712b9`, before any score. Runtime tree `159cfdad96259153940377dbcd84b7d47a6987a6` was unchanged. Retrieved the remote commit and ran in the clean isolated checkout. Five independent input, overlap, and rejection tests passed. Dependencies were pinned and verified: Python 3.12.16, NumPy 2.4.6, FAISS CPU 1.16.1, packaging 26.3. Generated deterministic normalized float32 19,000 x 384 clustered vectors and 256 independent query vectors; this cardinality/dimension approximates the requested #825 scale and the native MiniLM representation dimension, not its distribution. No representation model was executed, no real user memories, benchmark text, or answer labels were accessed.

The native route in `reference/agentmem_ref/runtime/vector_retrieval.py` declares a deliberate exact cosine scan. The default accepted v6 AMB and LongMemEval lanes defer the semantic route; AMB contains 35 beliefs, not 19k. The pinned ONNX model directory was not present in the environment. Index-only synthetic results are not frozen lane evidence, retrieval relevance, strict task success, nor a substitute for #825's actual indexed-baseline/public API comparison. The full LME planes and AMB scoped corpora remain to be executed under an independently frozen representation/index profile and full lifecycle controls.

## Measured comparative results

Three independent process builds/arms in pre-frozen rotated order. Single FAISS CPU thread; 16 warmup queries, then all 256 queries timed separately per repetition at top 50. IndexFlatIP is an optimized exact normalized-vector reference rather than an intentionally slow Python baseline. Exact score ties at all measured cutoffs: zero. Each result ranking ID matrix was SHA-256 identical across **all nine** runs, with overlap recall@1, @3, @5, @10, @30 and @50 exactly 1.0. This fixture is clustered and easy for both tested indices; no claim of perfect general ANN recall is made.

| Index | Mean exact-neighbor overlap @10 / @50 | Query p50 / p95 (µs) | Build median (ms wall) | Serialized bytes |
| --- | ---: | ---: | ---: | ---: |
| Exact FlatIP | 1.000 / 1.000 | 955.982 / 1,318.998 | 9.193 | 29,184,045 |
| HNSWFlat, M32, efConstruction128, efSearch128 | 1.000 / 1.000 | 212.314 / 478.914 | 4,735.147 | 34,354,818 |
| IVFFlat, nlist128, nprobe16 | 1.000 / 1.000 | 130.887 / 232.561 | 365.580 | 29,533,771 |

Median/p95 are pooled 768 measured calls per arm on a shared cloud host, not exclusive-host performance guarantees. HNSW and IVFFlat clear the frozen synthetic recall/latency thresholds. IVF's median query and build latency and serialized size are lower here, motivating an IVF-first independent follow-up. In-memory process peak RSS was also sampled, but vector-generation allocations set the high-water mark before index construction (all incremental deltas zero, absolute peak ~149,300 KiB, approximately 146 MiB); **zero delta is not zero index memory**. Serialized bytes are an exact representation-size metric, not process RSS. A later dedicated memory probe should isolate allocation phases and measure steady-state memory/cold reopen.

## Reproduction

From this directory with Python 3.12 and a fresh venv:
```sh
python -m pip install -r requirements.txt
python -m unittest -v test_benchmark.py
python benchmark.py --out run.json
```

No benchmark gold is read. Digest-bound raw generated output `raw-measurements.json.gz` contains all 2,304 per-query timing samples and prefix-overlap counts, input and ranking hashes, all build/RSS measurements and software identity; IDs are represented by complete ranking-matrix digests. `summary.json` binds the full raw byte and gzip digests, source/profile IDs and comparative statistics. Timings naturally vary, while input and index-ranking identity repeated exactly on this host/library configuration.

## Remaining acceptance gates

Execute actual frozen AMB and both LongMemEval planes with the pinned representation, same eligible corpus and metric definitions, complete query cohorts and exact-vs-ANN retrieval comparison. Handle profile-specific small corpus feasibility without inventing a result for IVF. Independently test per-scope candidate partitions, update/delete/rebuild/restart behavior, derived index state, and measured memory as well as score/latency. Obtain review and select/decline the production index separately. No default runtime changes; no accepted lane edits; #851 remains open.

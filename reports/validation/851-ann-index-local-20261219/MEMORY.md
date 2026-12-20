# #851 synthetic 19k isolated resident-memory measurement

**Independent supplemental measurement; no replacement of the earlier results.** Exact pre-frozen source and profile `1fea9ce45121e3b067a865722f960f4edc590114`, fetched clean before execution. Two new parser/invalid-accounting tests passed. Source is evaluation-only and unchanged runtime tree. Same pinned FAISS 1.16.1/NumPy 2.4.6 single-thread configuration, identical 19,000 x 384 synthetic inputs and 256 queries from the preceding profile, verified via frozen document and ranking-matrix SHA-256 digests. Each index was rebuilt and written in a separate process, then deserialized directly into a fresh query worker process; three repetitions per index. No memory-mapped *index* or model, and no corpus matrix loaded in the query process.

Each query worker had the small query vector matrix touched before its first Linux `/proc/self/smaps_rollup` measurement; runtime import/FAISS initialization was already present. Resident set (RSS), proportionally shared set (PSS) and private clean+dirty pages were measured before index deserialization, immediately after load, and after actual 256 top-50 searches. Raw paired baseline subtractions recorded separately from representation file size. Ranking matrix SHA-256 was identical to the original synthetic profile in all nine independent reopen runs. The process and query page accounting is real on this Linux host, but additional library allocations and code pages are included in process deltas, not pure index malloc accounting. No claim of cold disk timing, allocator-isolated accuracy, peak construction memory, model memory or locked/exclusive memory.

| Index | Median loaded RSS delta KiB | Median post-query RSS delta KiB (range) | Median post-query PSS delta KiB | Median post-query private delta KiB |
| --- | ---: | ---: | ---: | ---: |
| Exact FlatIP | 30,764 | 31,784 (31,724–31,788) | 31,748 | 31,712 |
| HNSWFlat M32 | 35,756 | 36,904 (36,836–36,904) | 36,868 | 36,832 |
| IVFFlat nlist128/nprobe16 | 31,044 | 32,072 (32,072–32,072) | 32,036 | 32,000 |

The comparison now supplies measured resident memory in addition to serialized bytes for the earlier synthetic profile. Against optimized FlatIP at this specific cardinality, IVF adds 288 KiB median post-query RSS in this experiment; HNSW adds 5,120 KiB. This supports the synthetic IVF-first follow-up, not a real frozen benchmark or product recommendation. The earlier benchmark's high-water-mark limitation remains historically accurate for that separate measurement.

Reproduce with its original dependencies and this directory:
```sh
python -m unittest -v test_measure_memory.py
python measure_memory.py --out memory-run.json
```
`memory-raw.json` preserves all nine exact measured phases, absolute RSS/PSS/private metrics, paired deltas, representation-file sizes and post-reopen ranking identity; `memory-summary.json` binds the exact source/profile/result digests. The temporary corpus and index binary files are generated and discarded. Actual AMB physical qualification is separate, with IVF unsupported for tiny partitions. Both full LME planes, frozen ANN task relevance, governed incremental/index lifecycle qualification, and formal production decision remain unqualified. #851 remains OPEN.

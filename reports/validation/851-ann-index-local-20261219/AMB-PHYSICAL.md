# Independent physical index measurement on frozen AMB inputs

Disposition: **real pinned representation / full input selection, index-only, #851 remains open**. Exact FlatIP is preferred for the actual AMB-sized corpus; IVF unsupported at this cardinality; prior synthetic 19k IVF-first follow-up recommendation is unchanged for that separate profile.

Source and index parameters frozen remotely at `93f3b23619295942a5f8491357b7506f48d180e8` before the first embedding/index score, fetched and verified clean. The 5 new independent tests passed. The parent runtime tree is unchanged. The upstream loader source was independently acquired at revision `03c1d0f1d27da63034f0931121c858faba512383`, exact blob `47432e9c1bc8119cfc11f00c68620314c6692f9c`. Both original frozen fixtures were acquired and rehashed individually; combined SHA-256 `caf5869bd3f393bd539a8cfc507743d5850f9d84b1bc6ee4be25556555a682dd`. The runtime's existing ONNX sentence representation provider verified all six pinned model files locally and exact representation configuration digest `sha256:7447705443160d1ae7c1de49902b786bd3f578d06e7125c05dabaed52dd31aee`. Numeric dependency pins and FAISS CPU 1.16.1 were verified; no substitute representation or API.

The index-only harness reproduces the pinned loader's text assembly from documented fields and passes solely the projected public text, ID, user and return-budget fields to the physical-index comparator. No expected labels, categories, scope tags, metadata or gold are input to indexing, searching or parameter choice. No AMB scorer, facade retrieval policy, admission, pinned facts or accepted lane score is executed. The two physical indices share precisely the same provider-generated normalized float32 vectors and per-user corpus partition. This is **not** an accepted AMB benchmark replay. Raw measurements include public fixture IDs, not raw belief/query text, model weights or external harness source.

## Results

All 35 corpus documents and all 77 frozen cases in fixture order were represented. The two populated partitions contain 34 and 1 vectors. Four blank-query cases, one zero-budget case and one empty eligible corpus case were carried through selection with no physical search and no invented recall value. This leaves 71 searched cases, three repetitions each.

| Candidate | Physical exact top-k overlap | Exact-order equality | Median / p95 query µs | Median build ms | Serialized bytes for both partitions |
| --- | ---: | ---: | ---: | ---: | ---: |
| Exact FlatIP control | 1.000 | 213/213 | 5.258 / 8.259 | 0.0255 | 53,850 |
| HNSWFlat M8, efConstruction64, efSearch64 | 1.000 | 213/213 | 9.004 / 12.919 | 0.3951 | 57,256 |
| IVFFlat | Unsupported | Unsupported | Unsupported | Unsupported | Unsupported |

There were no exact-score ties at the searched cutoffs. Query-latency estimates pool 213 physical search durations per index on a shared cloud host; they exclude representation acquisition, warm-up and serialization. Exact pinned-model representation acquisition was separately measured: 642.02 ms for the 35 documents; 460.87 ms for the 71 active query embeddings. Index build timings are for creation/add of both populated partitions; serialized bytes are not resident memory. The named profile intentionally refuses nlist=1 exhaustive clustering and declares an IVF training minimum of 39 vectors per centroid and nlist>=2 before scoring. Neither populated partition reaches that threshold. Do not manufacture an IVF result or pool otherwise separate user partitions to produce one.

**Decision:** retain exact search for AMB-sized partitions: HNSW produced no physical ranking changes, and has higher median/tail query latency, slower build and larger serialized footprint at this size. This does not select the Agent Memory runtime default, predict benchmark relevance, or refute the earlier 19k synthetic IVF-first follow-up. Exact model, genuine dataset/text and all-case selection are now physically measured for AMB; full frozen AMB task scoring, both LongMemEval planes under a distinct ANN profile, actual index resident memory and governed lifecycle integration remain unresolved.

## Reproduction

Use a Python 3.12 environment with this directory's FAISS pins and the exact repository reference and semantic requirements. Independently retrieve the two pinned public fixture files to a local directory and the pinned provider model to a verified model directory. From this directory with the reference package on PYTHONPATH:

```sh
python -m unittest -v test_benchmark_amb.py
python benchmark_amb.py --fixtures /path/to/frozen/amb-fixtures --model /path/to/pinned/model --out amb-run.json
```

`amb-profile.json` binds fixture and model/config identities, numeric deps, corpus and query counts, frozen index parameters, selection policy and diagnostic-only decision rule. `amb-raw-measurements.json.gz` preserves all six arm outcomes (77 rows each), ranking IDs, latencies, selection status, per-case exact-neighbor overlap and identity digests; `amb-summary.json` rebinds the compressed/raw bytes to the exact source and settings. No accepted lane, baseline register, protected runtime or release claim changed.

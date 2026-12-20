"""Evaluation-only ANN index comparison. Never imports or alters runtime."""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import resource
import subprocess
import sys
import time

for var in ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[var] = '1'

import faiss
import numpy as np

HERE = Path(__file__).resolve().parent


def load_profile() -> dict:
    return json.loads((HERE / 'profile.json').read_text())


def check_versions(p: dict) -> None:
    for name, version in p['libraries'].items():
        if importlib.metadata.version(name) != version:
            raise ValueError(f'unpinned library: {name}')


def normalize(x):
    x = np.ascontiguousarray(x, dtype=np.float32)
    norms = np.linalg.norm(x, axis=1, keepdims=True)
    if not np.all(np.isfinite(norms)) or np.any(norms == 0):
        raise ValueError('invalid vector norm')
    return np.ascontiguousarray(x / norms, dtype=np.float32)


def dataset(p):
    # Independent streams share centroids but neither query vectors nor gold
    # labels become index training inputs. No repository or external text used.
    c_rng, d_rng, q_rng = (np.random.default_rng(s) for s in
                          np.random.SeedSequence(p['seed']).spawn(3))
    d = p['dimensions']
    c = p['clusters']
    centroids = normalize(c_rng.standard_normal((c, d), dtype=np.float32))

    def vectors(rng, count, noise):
        labels = rng.integers(0, c, count)
        return normalize(centroids[labels] + (np.float32(noise / np.sqrt(d))
                    * rng.standard_normal((count, d), dtype=np.float32)))

    return (vectors(d_rng, p['documents'], p['document_noise']),
            vectors(q_rng, p['queries'], p['query_noise']))


def digest_matrix(x):
    return hashlib.sha256(np.ascontiguousarray(x.astype(x.dtype.newbyteorder('<'))).tobytes()).hexdigest()


def validate_results(ids, n, k, queries=None):
    if ids.ndim != 2 or ids.shape[1] != k or (queries is not None and ids.shape[0] != queries):
        raise ValueError('wrong result shape')
    if not np.issubdtype(ids.dtype, np.integer):
        raise ValueError('ranking ids must be integers')
    if np.any(ids < 0) or np.any(ids >= n):
        raise ValueError('unavailable or out-of-corpus id')
    if any(len(set(row)) != k for row in ids.tolist()):
        raise ValueError('duplicate ranking id')


def overlap_counts(exact, candidate, ks, n):
    if exact.shape != candidate.shape:
        raise ValueError('exact and candidate query sets differ')
    validate_results(exact, n, max(ks))
    validate_results(candidate, n, max(ks))
    return {str(k): [len(set(a[:k]) & set(b[:k])) for a,b in
                       zip(exact.tolist(), candidate.tolist(), strict=True)] for k in ks}


def build(kind, p, docs):
    cfg, dimensions = p['index_settings'][kind], p['dimensions']
    if kind == 'flat':
        index = faiss.IndexFlatIP(dimensions)
    elif kind == 'hnsw':
        index = faiss.IndexHNSWFlat(dimensions, cfg['M'], faiss.METRIC_INNER_PRODUCT)
        index.hnsw.efConstruction = cfg['efConstruction']
        index.hnsw.efSearch = cfg['efSearch']
    elif kind == 'ivf':
        index = faiss.IndexIVFFlat(faiss.IndexFlatIP(dimensions), dimensions,
                                   cfg['nlist'], faiss.METRIC_INNER_PRODUCT)
        index.cp.seed = cfg['seed']
        index.cp.niter = cfg['niter']
        index.train(docs[:cfg['train_rows']])
        index.nprobe = cfg['nprobe']
    else:
        raise ValueError(kind)
    index.add(docs)
    if index.ntotal != len(docs):
        raise ValueError('index size mismatch')
    return index


def measure_worker(kind, p, output):
    check_versions(p)
    faiss.omp_set_num_threads(p['threads'])
    docs, queries = dataset(p)
    k = max(p['k'])
    rss_prior = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    cpu0, wall0 = time.process_time_ns(), time.perf_counter_ns()
    index = build(kind, p, docs)
    build_wall_ms = (time.perf_counter_ns() - wall0) / 1e6
    build_cpu_ms = (time.process_time_ns() - cpu0) / 1e6
    rss_build = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    for query in queries[:p['warmup_queries']]:
        index.search(query[None, :], k)
    durations, ranks, scores = [], [], []
    for query in queries:
        t = time.perf_counter_ns()
        sim, ids = index.search(query[None,:], k)
        durations.append((time.perf_counter_ns() - t) / 1e3)
        ranks.append(ids[0])
        scores.append(sim[0])
    ids, scores = np.asarray(ranks), np.asarray(scores)
    validate_results(ids, len(docs), k, len(queries))
    if not np.all(np.isfinite(scores)) or np.any(np.diff(scores, axis=1) > 1e-6):
        raise ValueError('nonfinite or unsorted scores')
    # A separate, untimed exact search at k+1 checks cutoff ties explicitly.
    # Strict ID-overlap recall is ambiguous at such ties; refuse the profile.
    tie_counts = None
    if kind == 'flat':
        tie_counts = {str(cutoff): 0 for cutoff in p['k']}
        for row in queries:
            sim, _ = index.search(row[None, :], k+1)
            for cutoff in p['k']:
                tie_counts[str(cutoff)] += int(sim[0,cutoff-1] == sim[0,cutoff])
        if any(tie_counts.values()):
            raise ValueError('exact cosine score tied at cutoff')
    # One serialized size, independent of transient process RSS. Record RSS
    # before serialization so serialization allocation is excluded.
    rss_search = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    serialized_size = int(faiss.serialize_index(index).nbytes)
    raw = dict(index=kind, document_sha256=digest_matrix(docs), query_sha256=digest_matrix(queries),
        ids_sha256=digest_matrix(ids), ids=ids.tolist(), query_latency_us=durations,
        exact_cutoff_ties=tie_counts,
        build_wall_ms=build_wall_ms, build_cpu_ms=build_cpu_ms,
        rss_before_build_kib=rss_prior, rss_after_build_kib=rss_build,
        rss_after_search_kib=rss_search, serialized_bytes=serialized_size,
        faiss_compile_options=faiss.get_compile_options(), thread_count=faiss.omp_get_max_threads())
    output.write_text(json.dumps(raw, sort_keys=True), encoding='utf-8')


def summarize(runs, p):
    reference = next(r for r in runs if r['index'] == 'flat')
    if any((r['document_sha256'], r['query_sha256']) !=
           (reference['document_sha256'], reference['query_sha256']) for r in runs):
        raise ValueError('different input vectors')
    ranks = np.asarray(reference['ids'])
    rows = {}
    for kind in p['index_settings']:
        group = [r for r in runs if r['index'] == kind]
        if len(group) != p['repetitions']:
            raise ValueError('not all repetitions present')
        overlaps = [overlap_counts(ranks, np.asarray(r['ids']), p['k'], p['documents']) for r in group]
        if kind == 'flat' and any(x != int(k) for o in overlaps for k, counts in o.items() for x in counts):
            raise ValueError('inconsistent exact reference')
        latency = [v for r in group for v in r['query_latency_us']]
        rows[kind] = dict(
            recall={k: float(np.mean([x / int(k) for o in overlaps for x in o[k]])) for k in overlaps[0]},
            minimum_run_recall={k: min(float(np.mean(o[k])) / int(k) for o in overlaps) for k in overlaps[0]},
            query_median_us=float(np.median(latency)), query_p95_us=float(np.quantile(latency,.95)),
            build_wall_median_ms=float(np.median([r['build_wall_ms'] for r in group])),
            build_cpu_median_ms=float(np.median([r['build_cpu_ms'] for r in group])),
            serialized_bytes=[r['serialized_bytes'] for r in group],
            incremental_process_peak_rss_kib=[max(0, r['rss_after_search_kib'] - r['rss_before_build_kib']) for r in group],
            deterministic_ids=len({r['ids_sha256'] for r in group})==1)
        for r, o in zip(group, overlaps, strict=True):
            r['overlap_counts'] = o
            del r['ids']
    return rows


def run(p, output):
    check_versions(p)
    import tempfile
    runs = []
    with tempfile.TemporaryDirectory() as temp:
        raw = Path(temp) / 'raw.json'
        for i, order in enumerate(p['index_order']):
            for kind in order:
                subprocess.run([sys.executable, str(Path(__file__).resolve()),
                    '--worker', kind, '--out', str(raw)], check=True)
                runs.append(dict(repetition=i+1, **json.loads(raw.read_text())))
    summary = summarize(runs, p)
    recommended = [kind for kind in ('hnsw','ivf')
                   if summary[kind]['recall']['10'] >= .95
                   and summary[kind]['recall']['50'] >= .90
                   and summary[kind]['query_median_us'] < summary['flat']['query_median_us']]
    result = dict(profile=p, profile_sha256=hashlib.sha256((HERE/'profile.json').read_bytes()).hexdigest(),
                  source_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  python=sys.version, platform=platform.platform(), machine=platform.machine(),
                  worker_runs=runs, summary=summary, recommended_synthetic_options=recommended,
                  off_profile_claims='none: no model or frozen benchmark execution, no runtime change')
    output.write_text(json.dumps(result, indent=2, sort_keys=True)+'\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--worker', choices=['flat','hnsw','ivf'])
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    profile = load_profile()
    if args.worker:
        measure_worker(args.worker, profile, args.out)
    else:
        run(profile, args.out)

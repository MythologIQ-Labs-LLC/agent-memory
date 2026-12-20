"""Index-only physical ANN comparison on pinned public AMB input text.

No scoring labels, expected beliefs, category or metadata enter index construction
or search. No invocation of the runtime facade or benchmark scorer.
"""
from __future__ import annotations

import argparse
from collections import defaultdict, Counter
import hashlib
import importlib.metadata
import json
from pathlib import Path
import platform
import sys
import time

from benchmark import faiss, np, normalize, digest_matrix, validate_results
from agentmem_ref.runtime.representation_onnx import OnnxSentenceEmbeddingProvider

HERE = Path(__file__).resolve().parent


def profile():
    return json.loads((HERE/'amb-profile.json').read_text())


def load_inputs(directory, p):
    raw = []
    for name, expected in p['fixture_sha256'].items():
        payload = (directory/name).read_bytes()
        if hashlib.sha256(payload).hexdigest() != expected:
            raise ValueError(f'fixture digest mismatch: {name}')
        raw.append(payload)
    if hashlib.sha256(b''.join(raw)).hexdigest() != p['combined_input_sha256']:
        raise ValueError('combined input digest mismatch')
    # The upstream loader's field projection is reproduced using its pinned
    # audited _belief_to_text and load_queries definitions. Only the following
    # allowed keys are projected; expect blocks are never read.
    documents = []
    for row in json.loads(raw[0]):
        parts = [row.get('canonical_name'), *(row.get('aliases') or []),
                 row.get('content'), row.get('why_it_matters')]
        documents.append((row['_id'],row['user_id'],' '.join(part for part in parts if part)))
    queries = [(row['caseId'],row.get('userId') or 'test-user',row['query'],
                (row.get('budget') or {}).get('maxBeliefs',p['default_k']))
               for row in json.loads(raw[1])]
    if (len(documents) != p['documents'] or len(queries) != p['queries']
        or len({row[0] for row in documents}) != len(documents)
        or len({row[0] for row in queries}) != len(queries)):
        raise ValueError('incomplete or repeated corpus/query identity')
    if any(type(row[3]) is not int or row[3] < 0 for row in queries):
        raise ValueError('invalid budget')
    return documents, queries


def search_plan(query, partitions):
    qid, user, text, k = query
    if not text.strip():
        return 'blank_query', 0
    if k == 0:
        return 'zero_budget', 0
    if user not in partitions:
        return 'no_eligible_corpus', 0
    return 'searched', min(k, len(partitions[user]))


def sync_provider(p, model):
    for lib, expected in p['libraries'].items():
        if importlib.metadata.version(lib) != expected:
            raise ValueError(f'library mismatch: {lib}')
    provider = OnnxSentenceEmbeddingProvider(model)
    if (provider.spec.config_digest != p['representation_config_digest']
        or provider.spec.representation_ref != p['representation_ref']
        or provider.spec.representation_version != p['representation_version']
        or provider.spec.dimensions != 384):
        raise ValueError('representation mismatch')
    return provider


def embed_inputs(documents, queries, provider):
    # Record pure embedding acquisition separately from physical-index query/build
    # timing. Shared vectors are reused without modifications across all arms.
    docs = defaultdict(list)
    doc_ids = defaultdict(list)
    t = time.perf_counter_ns()
    for doc_id, user, text in documents:
        docs[user].append(provider.embed(text))
        doc_ids[user].append(doc_id)
    docs = {user:normalize(vectors) for user,vectors in docs.items()}
    doc_wall_ms = (time.perf_counter_ns()-t)/1e6

    qvecs = {}
    plans = {}
    t = time.perf_counter_ns()
    for query in queries:
        qid = query[0]
        plan = search_plan(query, docs)
        plans[qid] = plan
        if plan[0] == 'searched':
            qvecs[qid] = normalize([provider.embed(query[2])])
    query_wall_ms = (time.perf_counter_ns()-t)/1e6
    return docs, doc_ids, qvecs, plans, doc_wall_ms, query_wall_ms


def create_indices(kind, p, docs):
    indices = {}
    for user,vectors in docs.items():
        if kind == 'flat':
            index = faiss.IndexFlatIP(vectors.shape[1])
        elif kind == 'hnsw':
            cfg = p['index_settings']['hnsw']
            index = faiss.IndexHNSWFlat(vectors.shape[1],cfg['M'],faiss.METRIC_INNER_PRODUCT)
            index.hnsw.efConstruction = cfg['efConstruction']
            index.hnsw.efSearch = cfg['efSearch']
        else:
            raise ValueError('unsupported index kind')
        index.add(vectors)
        if index.ntotal != len(vectors):
            raise ValueError('incomplete index')
        indices[user]=index
    return indices


def evaluate_arm(kind,p,docs,doc_ids,qvecs,plans,queries):
    t=time.perf_counter_ns()
    indices=create_indices(kind,p,docs)
    build_ms=(time.perf_counter_ns()-t)/1e6
    for query in [q for q in queries if plans[q[0]][0]=='searched'][:p['warmup_queries']]:
        qid,user,*_=query
        indices[user].search(qvecs[qid],plans[qid][1])
    results=[]
    for qid,user,_,requested in queries:
        status,k=plans[qid]
        ids=[]
        latency=None
        tied_cutoff=False
        if status=='searched':
            t=time.perf_counter_ns()
            scores,indices_ids=indices[user].search(qvecs[qid],k)
            latency=(time.perf_counter_ns()-t)/1e3
            validate_results(indices_ids,len(docs[user]),k,1)
            if not np.isfinite(scores).all():
                raise ValueError('nonfinite similarity')
            ids=[doc_ids[user][i] for i in indices_ids[0]]
            if kind=='flat' and k<len(docs[user]):
                scores_plus,_=indices[user].search(qvecs[qid],k+1)
                tied_cutoff=bool(scores_plus[0,k-1]==scores_plus[0,k])
                if tied_cutoff:
                    raise ValueError('exact score tie at index cutoff')
        results.append(dict(query_id=qid,status=status,requested_k=requested,effective_k=k,
                            ranked_ids=ids,query_latency_us=latency,exact_tied_cutoff=tied_cutoff if kind=='flat' else None))
    return dict(kind=kind,results=results,build_wall_ms=build_ms,
                serialized_bytes=sum(int(faiss.serialize_index(i).nbytes) for i in indices.values()))


def pair(exact,candidate):
    if len(exact)!=len(candidate):
        raise ValueError('different query cohorts')
    output=[]
    for e,c in zip(exact,candidate,strict=True):
        for field in ('query_id','status','requested_k','effective_k'):
            if e[field]!=c[field]:
                raise ValueError('mismatched query identity')
        if e['status']!='searched':
            if e['ranked_ids'] or c['ranked_ids']:
                raise ValueError('empty query returned results')
            recall=None
        else:
            k=e['effective_k']
            if len(set(e['ranked_ids']))!=k or len(set(c['ranked_ids']))!=k:
                raise ValueError('incomplete rankings')
            recall=len(set(e['ranked_ids'])&set(c['ranked_ids']))/k
        output.append(dict(query_id=e['query_id'],status=e['status'],effective_k=e['effective_k'],
                           overlap_recall=recall,exact_order_equal=e['ranked_ids']==c['ranked_ids']))
    return output


def run(directory,model,out):
    p=profile()
    faiss.omp_set_num_threads(p['threads'])
    documents, queries=load_inputs(directory,p)
    provider=sync_provider(p,model)
    docs, doc_ids, qvecs, plans, doc_ms, query_ms=embed_inputs(documents,queries,provider)
    runs=[]
    for rep,order in enumerate(p['index_order']):
        each={kind:evaluate_arm(kind,p,docs,doc_ids,qvecs,plans,queries) for kind in order}
        paired=pair(each['flat']['results'],each['hnsw']['results'])
        runs.append(dict(repetition=rep+1,arms=each,paired=paired))
    summary={}
    for kind in ('flat','hnsw'):
        arms=[r['arms'][kind] for r in runs]
        times=[x['query_latency_us'] for a in arms for x in a['results'] if x['query_latency_us'] is not None]
        summary[kind]=dict(median_query_us=float(np.median(times)),p95_query_us=float(np.quantile(times,.95)),
             median_build_ms=float(np.median([a['build_wall_ms'] for a in arms])),
             serialized_bytes=[a['serialized_bytes'] for a in arms])
    comparisons=[r for row in runs for r in row['paired'] if r['overlap_recall'] is not None]
    result=dict(profile=p,profile_sha256=hashlib.sha256((HERE/'amb-profile.json').read_bytes()).hexdigest(),
        source_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        input_counts=dict(documents=len(documents),queries=len(queries),
                          partitions={k:len(v) for k,v in docs.items()},
                          selection_status=dict(Counter(x[0] for x in plans.values()))),
        vector_sha256=dict(documents={u:digest_matrix(v) for u,v in docs.items()},
                       queries={q:digest_matrix(v) for q,v in qvecs.items()}),
        document_embedding_wall_ms=doc_ms,query_embedding_wall_ms=query_ms,
        runs=runs,summary=summary,
        hnsw_exact_neighbor_overlap=float(np.mean([r['overlap_recall'] for r in comparisons])),
        hnsw_exact_order_matches=sum(r['exact_order_equal'] for r in comparisons),
        searched_comparisons=len(comparisons),platform=platform.platform(),python=sys.version,
        runtime_task_score=None,ivf='unsupported',authority_effect='none')
    out.write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--fixtures',type=Path,required=True)
    parser.add_argument('--model',type=Path,required=True)
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args()
    run(args.fixtures,args.model,args.out)

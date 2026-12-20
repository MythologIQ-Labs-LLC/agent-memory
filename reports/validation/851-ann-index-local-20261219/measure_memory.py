"""Linux index-only resident-memory measurement, separate from earlier timing."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import platform
import subprocess
import sys
import tempfile

from benchmark import (build, check_versions, dataset, digest_matrix, faiss, load_profile,
                       np, validate_results)

HERE=Path(__file__).resolve().parent
METRICS=('Rss','Pss','Private_Clean','Private_Dirty')


def parse_rollup(raw):
    values={}
    for line in raw.splitlines():
        name,sep,text=line.partition(':')
        if not sep or name not in METRICS:
            continue
        fields=text.strip().split()
        if len(fields)!=2 or fields[1]!='kB' or not fields[0].isdigit() or name in values:
            raise ValueError('invalid memory accounting')
        values[name]=int(fields[0])
    if set(values)!=set(METRICS):
        raise ValueError('incomplete memory accounting')
    return values


def snapshot():
    return parse_rollup(Path('/proc/self/smaps_rollup').read_text())


def memory_profile():
    return json.loads((HERE/'memory-profile.json').read_text())


def query_worker(p, query_path, index_path, output):
    check_versions(p)
    faiss.omp_set_num_threads(p['threads'])
    queries=np.load(query_path,mmap_mode='r')
    # Fault in the small query matrix only; before index load there is no
    # document matrix in this process. Keep this array live throughout.
    if not np.isfinite(np.sum(queries,dtype=np.float64)):
        raise ValueError('bad query vectors')
    before=snapshot()
    index=faiss.read_index(str(index_path))
    loaded=snapshot()
    rows=[]
    for row in queries:
        _,ids=index.search(row[None,:],max(p['k']))
        rows.append(ids[0])
    ranked=np.asarray(rows)
    validate_results(ranked,p['documents'],max(p['k']),p['queries'])
    after=snapshot()
    result=dict(before=before,loaded=loaded,after=after,ranking_sha256=digest_matrix(ranked),
                query_sha256=digest_matrix(queries),serialized_bytes=index_path.stat().st_size,
                delta_loaded_kib={k:loaded[k]-before[k] for k in METRICS},
                delta_after_kib={k:after[k]-before[k] for k in METRICS})
    output.write_text(json.dumps(result))


def build_worker(kind,p,doc_path,index_path):
    check_versions(p)
    faiss.omp_set_num_threads(p['threads'])
    docs=np.load(doc_path,mmap_mode='r')
    index=build(kind,p,docs)
    faiss.write_index(index,str(index_path))


def run(output):
    p=load_profile()
    m=memory_profile()
    check_versions(p)
    docs,queries=dataset(p)
    if digest_matrix(docs)!=m['frozen_document_sha256']:
        raise ValueError('previous profile input mismatch')
    runs=[]
    with tempfile.TemporaryDirectory() as td:
        directory=Path(td)
        doc_path=directory/'docs.npy'
        query_path=directory/'queries.npy'
        index_path=directory/'index.bin'
        result_path=directory/'result.json'
        np.save(doc_path,docs)
        np.save(query_path,queries)
        for i,order in enumerate(p['index_order']):
            for kind in order:
                cmd=[sys.executable,str(Path(__file__).resolve()),'--index',str(index_path)]
                subprocess.run(cmd+['--build',kind,'--docs',str(doc_path)],check=True)
                subprocess.run(cmd+['--queries',str(query_path),'--out',str(result_path)],check=True)
                result=json.loads(result_path.read_text())
                if (result['ranking_sha256']!=m['frozen_rank_sha256']
                    or result['query_sha256']!=digest_matrix(queries)):
                    raise ValueError('rank/input digest mismatch after index deserialize')
                runs.append(dict(kind=kind,repetition=i+1,**result))
    summary={}
    for kind in p['index_settings']:
        rows=[r for r in runs if r['kind']==kind]
        if len(rows)!=p['repetitions']:
            raise ValueError('repetition mismatch')
        summary[kind]=dict(loaded_rss_delta_median_kib=float(np.median([r['delta_loaded_kib']['Rss'] for r in rows])),
            warm_rss_delta_median_kib=float(np.median([r['delta_after_kib']['Rss'] for r in rows])),
            warm_pss_delta_median_kib=float(np.median([r['delta_after_kib']['Pss'] for r in rows])),
            warm_private_delta_median_kib=float(np.median([r['delta_after_kib']['Private_Clean']+
                                                          r['delta_after_kib']['Private_Dirty'] for r in rows])),
            serialized_bytes=[r['serialized_bytes'] for r in rows],
            warm_rss_delta_range_kib=[min(r['delta_after_kib']['Rss'] for r in rows),
                                     max(r['delta_after_kib']['Rss'] for r in rows)])
    result=dict(profile=m,profile_sha256=hashlib.sha256((HERE/'memory-profile.json').read_bytes()).hexdigest(),
                source_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                summary=summary,runs=runs,platform=platform.platform(),python=sys.version)
    output.write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')


if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('--build',choices=['flat','hnsw','ivf'])
    ap.add_argument('--docs',type=Path)
    ap.add_argument('--queries',type=Path)
    ap.add_argument('--index',type=Path)
    ap.add_argument('--out',type=Path)
    a=ap.parse_args()
    p=load_profile()
    if a.build:
        build_worker(a.build,p,a.docs,a.index)
    elif a.queries:
        query_worker(p,a.queries,a.index,a.out)
    else:
        run(a.out)

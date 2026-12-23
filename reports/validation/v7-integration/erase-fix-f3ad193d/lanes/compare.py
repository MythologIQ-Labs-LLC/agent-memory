#!/usr/bin/env python3
"""Compare the erase-fix lane evidence with accepted v6 and the Dec 19 hosted v7 evidence."""
import gzip, json, sys
from pathlib import Path
B = Path(sys.argv[1]) / "reports/benchmarks"
AMB_TIMING = {"retrieve_time_ms"}
AMB_SUM_TIMING = {"ingestion_time_ms", "avg_retrieve_time_ms"}
def amb(dirpath):
    d = json.loads((dirpath / "single-turn.json").read_text())
    cases = {r["query_id"]: {k: v for k, v in r.items() if k not in AMB_TIMING} for r in d["results"]}
    summ = {k: v for k, v in d.items() if k != "results" and k not in AMB_SUM_TIMING}
    cf = None
    if (dirpath / "cross-fact.jsonl").exists():
        cf = [json.loads(l) for l in (dirpath / "cross-fact.jsonl").read_text().splitlines() if l.strip()]
    return d, cases, summ, cf
def cmp_amb(new, old):
    dn, cn, sn, fn = amb(new); do, co, so, fo = amb(old)
    eq = sum(1 for q in cn if q in co and cn[q] == co[q])
    sdiff = sorted(k for k in set(sn) | set(so) if sn.get(k) != so.get(k))
    out = {"cases": len(cn), "cases_equal": eq, "summary_fields_differing": sdiff,
           "correct": dn["correct"], "precision": round(dn["mean_precision"], 4), "recall": round(dn["mean_recall"], 4)}
    if fn is not None and fo is not None:
        out["cross_fact_records"] = len(fn); out["cross_fact_equal"] = sum(1 for a, b in zip(fn, fo) if a == b) if len(fn) == len(fo) else "count differs"
        out["limited_total"] = sum(r.get("limited_count", 0) for r in fn)
    return out
LME_KEYS = ("status", "gold", "ranked_top", "metrics", "runtime_error", "returned_count", "admitted_count", "candidate_count")
CF_KEYS = ("limited_count", "limited_item_ids", "refusal_counts")
def lme(dirpath, plane, backend):
    rows = json.loads(gzip.open(dirpath / "report.rows.json.gz").read())[plane][backend]
    rep = json.loads((dirpath / "report.json").read_text())
    return {r["question_id"]: r for r in rows}, rep["planes"][plane]["backends"][backend]
def cmp_lme(new, old, plane, backend="agent_memory"):
    rn, bn = lme(new, plane, backend); ro, bo = lme(old, plane, backend)
    assert sorted(rn) == sorted(ro)
    rt = sum(rn[q]["ranked_top"] == ro[q]["ranked_top"] for q in rn)
    me = sum(rn[q]["metrics"] == ro[q]["metrics"] for q in rn)
    cf = sum(({k: (rn[q].get("cross_fact") or {}).get(k) for k in CF_KEYS} == {k: (ro[q].get("cross_fact") or {}).get(k) for k in CF_KEYS}) for q in rn)
    allk = sum(all(rn[q].get(k) == ro[q].get(k) for k in LME_KEYS) for q in rn)
    head = {k: v for k, v in bn.items() if isinstance(v, (int, float)) and "second" not in k and "time" not in k}
    heado = {k: v for k, v in bo.items() if isinstance(v, (int, float)) and "second" not in k and "time" not in k}
    return {"questions": len(rn), "ranked_top_equal": rt, "metrics_equal": me, "cross_fact_equal": cf, "row_fields_equal": allk,
            "headline_numeric_differing": sorted(k for k in set(head) | set(heado) if head.get(k) != heado.get(k)),
            "headline": {k: bn[k] for k in bn if k in ("ndcg_any@10", "recall_all@50") or k.startswith("ndcg_any") or k.startswith("recall_all")} or None,
            "summary": bn.get("summary") or bn.get("aggregates")}
res = {"amb": {}, "longmemeval": {}}
A = B / "amb"
for m in ("agent-memory", "bm25", "mem0-explicit"):
    new = A / "amb-precisionmembench-retrieval-v7-scope-distinct-v2" / f"{m}-94cd17604a29"
    res["amb"][m] = {"vs_accepted_v6": cmp_amb(new, A / "amb-precisionmembench-retrieval-v6" / f"{m}-24048d55e26d"),
                     "vs_dec19_hosted": cmp_amb(new, A / "amb-precisionmembench-retrieval-v7-scope-distinct-v1" / f"{m}-a3906c270e51")}
L = B / "longmemeval"
v6dir = {p.name.rsplit("-", 1)[0]: p for p in (L / "longmemeval-s-retrieval-parity-v6").iterdir() if p.is_dir()}
for plane in ("session", "turn"):
    new = L / "longmemeval-s-retrieval-parity-v7-successor-v1" / f"agent_memory-{plane}-94cd17604a29"
    res["longmemeval"][plane] = {"vs_accepted_v6": cmp_lme(new, v6dir[f"agent_memory-{plane}"], plane),
                                 "vs_dec19_hosted": cmp_lme(new, L / "longmemeval-s-retrieval-parity-v7" / f"agent_memory-{plane}-a3906c270e51", plane)}
print(json.dumps(res, indent=1, sort_keys=True))

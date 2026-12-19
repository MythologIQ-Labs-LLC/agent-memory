import gzip,json,hashlib,sys
from pathlib import Path
plane=sys.argv[1]
raw=Path(f"/tmp/lme-v7-20261219/{plane}-agent_memory.json")
old_dir=next(Path("reports/benchmarks/longmemeval/longmemeval-s-retrieval-parity-v6").glob(f"agent_memory-{plane}-*"))
old_report=old_dir/"report.json"; old_rows=old_dir/"report.rows.json.gz"
new=json.loads(raw.read_text()); base=json.loads(old_report.read_text()); base_rows=json.load(gzip.open(old_rows))[plane]["agent_memory"]
nb=new["planes"][plane]["backends"]["agent_memory"]; bb=base["planes"][plane]["backends"]["agent_memory"]
rows=nb["rows"]
drop={"ingest_seconds","recall_seconds"}
def content(row):return {k:v for k,v in row.items() if k not in drop}
assert len(rows)==len(base_rows)==500
ids=[r["question_id"] for r in rows]; old_ids=[r["question_id"] for r in base_rows]
assert len(set(ids))==500 and ids==old_ids
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
identical=sum(content(r)==content(s) for r,s in zip(rows,base_rows))
summary_fields={k:nb[k]==bb.get(k) for k in nb if k not in {"rows","timing"}}
result={"evidence_class":"local_exact_cohort_diagnostic_not_hosted","acceptance":"not_granted","plane":plane,"expected_candidate":"a3906c270e517fb2e777efc04163c0821d323d6a","protected_runtime_tree":"975b09412b096a9eac4a92478e7d3a39700ba5d9","report_sha256":sha(raw),"baseline_report":str(old_report),"baseline_report_sha256":sha(old_report),"baseline_rows_sha256":sha(old_rows),"exact_input_equal":new["input"]==base["input"],"configuration_equal":new["execution"]["agent_memory_configuration"]==base["execution"]["agent_memory_configuration"],"same_order_unique_query_ids":True,"non_timing_identical_rows":identical,"row_count":len(rows),"excluded_row_fields":sorted(drop),"backend_summary_field_equality":summary_fields,"headline":nb["aggregate"]["headline"],"failures":nb["failures"],"run_execution_metadata":new["execution"]}
assert new["execution"]["agent_memory_revision"]==result["expected_candidate"] and not new["execution"]["agent_memory_worktree_dirty"]
assert result["exact_input_equal"] and result["configuration_equal"]
result["strict_non_timing_parity"]="EQUAL" if identical==500 and all(summary_fields.values()) else "DIFFERENT"
out=raw.with_name(f"{plane}-parity.json");out.write_text(json.dumps(result,sort_keys=True,indent=2)+"\n"); print(json.dumps({k:v for k,v in result.items() if k!="run_execution_metadata"},sort_keys=True))

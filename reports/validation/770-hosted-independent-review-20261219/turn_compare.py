from __future__ import annotations
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
from zipfile import ZipFile
from agentmem_ref.evaluation.same_harness_lane import lane_digest

ROOT=Path(__file__).resolve().parent.parent/"review770-independent"
REV="a3906c270e517fb2e777efc04163c0821d323d6a"
RUN="50578711582"
ART=17347131986
ARCHIVE_SHA="d6eb588aababd23a4cd86b3b459497aedea5d47b7144af3622cfebd327ad3838"
DATASET_SHA="d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442"
DECLARATION="981108866e45a46b9e96ab283517324d6349e586"
LANE="longmemeval-s-retrieval-parity-v7"
RUNTIME="975b09412b096a9eac4a92478e7d3a39700ba5d9"

def sha(b):
    return hashlib.sha256(b).hexdigest()

def canon(v):
    return json.dumps(v,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False)

def git(*args):
    return subprocess.check_output(["git","-C",str(ROOT),*args],text=True).strip()

def strip(v,excluded):
    return {k:val for k,val in v.items() if k not in excluded}

def verify():
    p=ROOT.parent/f"review770-{RUN}.zip"
    assert sha(p.read_bytes())==ARCHIVE_SHA
    assert not git("status","--porcelain")
    assert git("rev-parse",f"{REV}:reference/agentmem_ref")==RUNTIME
    assert git("rev-parse",f"{REV}:reports/runtime/baseline-v7-declaration.json")==DECLARATION
    with ZipFile(p) as z:
        names=set(z.namelist())
        assert names=={"execution-identity.json","files.txt","sha256.txt","lane-validation.json","turn-agent_memory.json"} and len(z.namelist())==len(names)
        m={line.split("  ",1)[1].removeprefix("./"):line.split("  ",1)[0] for line in z.read("sha256.txt").decode().splitlines()}
        assert set(m)==names-{"sha256.txt"}
        assert {x.removeprefix("./") for x in z.read("files.txt").decode().splitlines()}==set(m)
        assert all(sha(z.read(n))==v for n,v in m.items())
        ident=json.loads(z.read("execution-identity.json"))
        report=json.loads(z.read("turn-agent_memory.json"))
        validation=json.loads(z.read("lane-validation.json"))
        assert ident["agent_memory_revision"]==REV and str(ident["workflow_run_id"])==RUN
        assert ident["lane_id"]==LANE and ident["declaration_blob"]==DECLARATION and ident["runtime_baseline_state"]=="TRANSITION"
        assert ident["backend"]=="agent_memory" and ident["granularity"]=="turn" and ident["full_selection"] is True and ident["subset_size"]=="0"
        assert ident["authority_effect"]=="none"
        assert ident["input_sha256"]==DATASET_SHA
        lane_path=ident["lane_file"]
        assert git("rev-parse",f"{REV}:{lane_path}")==git("rev-parse",f"HEAD:{lane_path}")
        frozen=json.loads((ROOT/lane_path).read_bytes())
        digest=lane_digest(frozen)
        assert ident["lane_digest_sha256"]==validation["lane_digest_sha256"]==digest
        assert all(git("rev-parse",f"{REV}:{name}")==blob for name,blob in ident["source_blobs"].items())
        assert report["execution"]["agent_memory_revision"]==REV and report["execution"]["agent_memory_worktree_dirty"] is False
        assert report["execution"]["agent_memory_package_version"]==ident["resolved_packages"]["agent-memory-reference"]=="0.2.0"
        passes=report["execution"]["input_loading"]["passes"]
        assert len(passes)==2 and all(x["sha256"]==DATASET_SHA for x in passes)
        base=next((ROOT/"reports/benchmarks/longmemeval/longmemeval-s-retrieval-parity-v6").glob("agent_memory-turn-*"))
        prior=json.loads((base/"report.json").read_bytes())
        prior_rows=json.loads(gzip.decompress((base/"report.rows.json.gz").read_bytes()))["turn"]["agent_memory"]
        prior_evidence=json.loads((base/"evidence.json").read_bytes())
        assert all(sha((base/n).read_bytes())==prior_evidence["files"][n] for n in ("report.json","report.rows.json.gz"))
        n=report["planes"]["turn"]["backends"]["agent_memory"]
        o=prior["planes"]["turn"]["backends"]["agent_memory"]
        rows=n["rows"]
        assert len(rows)==len(prior_rows)==len({x["question_id"] for x in rows})==500
        assert [x["question_id"] for x in rows]==[x["question_id"] for x in prior_rows]
        excluded={"ingest_seconds","recall_seconds"}
        mismatch=[x["question_id"] for x,y in zip(rows,prior_rows) if canon(strip(x,excluded))!=canon(strip(y,excluded))]
        summaries=canon(strip(n,{"rows","timing"}))==canon(strip(o,{"rows","timing"}))
        assert not mismatch and summaries
        assert canon(report["input"])==canon(prior["input"])
        assert canon(report["execution"]["agent_memory_configuration"])==canon(prior["execution"]["agent_memory_configuration"])
        localpath=ROOT/"reports/validation/770-longmemeval-local-20261219/turn-agent_memory.json.gz"
        localraw=gzip.decompress(localpath.read_bytes())
        local=json.loads(localraw)
        receipt=json.loads((localpath.parent/"turn-parity.json").read_bytes())
        assert sha(localraw)==receipt["report_sha256"]
        lr=local["planes"]["turn"]["backends"]["agent_memory"]
        assert len(lr["rows"])==500
        local_mismatch=[x["question_id"] for x,y in zip(rows,lr["rows"]) if canon(strip(x,excluded))!=canon(strip(y,excluded))]
        local_summary_equal=canon(strip(n,{"rows","timing"}))==canon(strip(lr,{"rows","timing"}))
        assert not local_mismatch and local_summary_equal
        return {
            "scope":"independent hosted turn artifact verification, not benchmark execution or acceptance",
            "authority_effect":"none", "acceptance":"not_granted","reviewed_head":git("rev-parse","HEAD"),"executed_revision":REV,
            "runtime_tree":RUNTIME,"declaration_blob":DECLARATION,"lane_id":LANE,"lane_digest":digest,
            "workflow_run_id":RUN,"artifact_id":ART,"archive_sha256":ARCHIVE_SHA,"payload_hashes_verified":m,
            "source_pins_verified":ident["source_blobs"],"execution_identity":ident,"fixture_hashes_from_hosted":passes,
            "prior_v6_report_sha256":prior_evidence["files"]["report.json"],"prior_v6_rows_sha256":prior_evidence["files"]["report.rows.json.gz"],
            "local_raw_sha256":sha(localraw),"ordered_unique_question_ids_equal":True,"query_count":500,
            "non_timing_equal_rows_vs_v6":500-len(mismatch),"mismatches_vs_v6":mismatch,"non_timing_summary_eq_v6":summaries,"same_input":True,"same_configuration":True,
            "non_timing_equal_rows_vs_local":500-len(local_mismatch),"mismatches_vs_local":local_mismatch,"non_timing_summary_eq_local":local_summary_equal,
            "excluded_row_fields":sorted(excluded),"headline":n["aggregate"]["headline"],"failures":n["failures"],"scored_questions":n["aggregate"]["evaluated_question_count"],
        }

if __name__=="__main__":
    print(json.dumps(verify(),indent=2,sort_keys=True))

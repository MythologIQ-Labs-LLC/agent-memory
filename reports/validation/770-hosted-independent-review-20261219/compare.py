from __future__ import annotations
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
from zipfile import ZipFile

from agentmem_ref.evaluation.same_harness_lane import lane_digest

ROOT = Path(__file__).resolve().parent.parent / "review770-independent"
TOP = ROOT.parent
REV = "a3906c270e517fb2e777efc04163c0821d323d6a"
HEAD = "cfa21db8f143826dbf8d078b92f756edbd73ebff"
ARCHIVES = {
    "50519626278": (17322242729, "3b6049a7354ca736d790024b83a85b26a54fa2c8ff2fae5693b431080555773c"),
    "50519675929": (17322438766, "2eebbe7989781c816739c6c3de2c0aea8a02bd751455006d2fdbfc4841d79acc"),
    "50519711109": (17322367480, "5658a383227c3e728586eee3dbe25518f4e842bafd4a94f76a1d37e7a72cac96"),
    "50535406844": (17327829975, "b997d4b8838c85a2ff25d41ffd1c89e803d4de2c4a08c954968814817d965b07"),
}

def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()

def canon(v) -> str:
    return json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)

def git(*args) -> str:
    return subprocess.check_output(["git", "-C", str(ROOT), *args], text=True).strip()

def read_json(p: Path):
    return json.loads(p.read_bytes())

def strip(row, exclusions):
    return {k:v for k,v in row.items() if k not in exclusions}

def audit() -> dict:
    assert git("rev-parse", "HEAD") == HEAD
    assert not git("status", "--porcelain")
    runtime = git("rev-parse", f"{REV}:reference/agentmem_ref")
    assert runtime == git("rev-parse", "HEAD:reference/agentmem_ref")
    decl = git("rev-parse", f"{REV}:reports/runtime/baseline-v7-declaration.json")
    assert decl == git("rev-parse", "HEAD:reports/runtime/baseline-v7-declaration.json")
    result = {"scope": "independent hosted artifact and exact-source verification, not benchmark execution", "authority_effect":"none", "acceptance":"not_granted", "reviewed_head":HEAD,"executed_revision":REV,"runtime_tree":runtime,"declaration_blob":decl,"rows":[]}
    paths = sorted(ROOT.glob("reports/benchmarks/amb/amb-precisionmembench-retrieval-v7-scope-distinct-v1/*-a3906c270e51")) + sorted(ROOT.glob("reports/benchmarks/longmemeval/longmemeval-s-retrieval-parity-v7/agent_memory-session-a3906c270e51"))
    for p in paths:
        e = read_json(p/"evidence.json")
        run = e["workflow_run"]["id"]
        artifact_id, expected = ARCHIVES[run]
        zpath = TOP/f"review770-{run}.zip"
        assert sha(zpath.read_bytes()) == expected
        with ZipFile(zpath) as z:
            names = set(z.namelist())
            assert len(names) == len(z.namelist())
            m = {line.split("  ",1)[1].removeprefix("./"):line.split("  ",1)[0] for line in z.read("sha256.txt").decode().splitlines()}
            assert set(m) == names - {"sha256.txt"}
            assert {x.removeprefix("./") for x in z.read("files.txt").decode().splitlines()} == set(m)
            assert all(sha(z.read(n)) == v for n,v in m.items())
            assert all(sha((p/n).read_bytes()) == v for n,v in e["files"].items())
            ident=json.loads(z.read("execution-identity.json"))
            assert canon(ident)==canon(e["execution"])
            assert ident["agent_memory_revision"]==REV and str(ident["workflow_run_id"])==str(run)
            digest=lane_digest(read_json(ROOT/e["lane_file"]))
            assert ident["lane_digest_sha256"]==e["lane_digest_at_execution"]==digest
            assert git("rev-parse",f"{REV}:{e['lane_file']}")==git("rev-parse",f"HEAD:{e['lane_file']}")
            assert ident["declaration_blob"]==decl and ident["full_selection"] is True
            src=ident.get("bridge_blobs",ident.get("source_blobs",{}))
            assert all(git("rev-parse",f"{REV}:{name}")==blob for name,blob in src.items())
            row={"run":run,"artifact_id":artifact_id,"archive_sha256":expected,"lane_id":e["lane_id"],"lane_digest":digest,"inventory_payloads_verified":len(m),"committed_payloads_verified":len(e["files"]),"artifact_identity_matches_evidence":True,"candidate_source_pins_verified":src}
            if e["lane_id"].startswith("amb-"):
                name=next(n for n in names if n.endswith("/retrieval/single-turn.json"))
                assert (p/"single-turn.json").read_bytes()==z.read(name)
                assert all((p/n).read_bytes()==z.read(n) for n in e["files"] if n!="single-turn.json")
                b=ROOT/"reports/benchmarks/amb/amb-precisionmembench-retrieval-v6"/f"{ident['memory']}-24048d55e26d"
                new,old=json.loads(z.read(name)),read_json(b/"single-turn.json")
                old_e=read_json(b/"evidence.json")
                assert sha((b/"single-turn.json").read_bytes())==old_e["files"]["single-turn.json"]
                n,o=new["results"],old["results"]
                assert len(n)==len(o)==77 and [x["query_id"] for x in n]==[x["query_id"] for x in o] and len({x["query_id"] for x in n})==77
                excluded={"retrieve_time_ms"}
                mismatches=[x["query_id"] for x,y in zip(n,o) if canon(strip(x,excluded))!=canon(strip(y,excluded))]
                row.update({"backend":ident["memory"],"query_count":77,"ordered_unique_ids_equal":True,"non_timing_equal":77-len(mismatches),"mismatched_query_ids":mismatches,"excluded_row_fields":sorted(excluded),"raw_report_exact":True,"accepted_v6_raw_sha256":old_e["files"]["single-turn.json"]})
                if ident["memory"]=="agent-memory":
                    raw_old=(b/"cross-fact.jsonl").read_bytes()
                    assert sha(raw_old)==old_e["files"]["cross-fact.jsonl"]
                    a,c=[json.loads(s) for s in z.read("cross-fact.jsonl").decode().splitlines()],[json.loads(s) for s in raw_old.decode().splitlines()]
                    assert len(a)==len(c)==73 and canon(a)==canon(c)
                    row["cross_fact_equal"]=73
            else:
                report=read_json(p/"report.json")
                rows=json.loads(gzip.decompress((p/"report.rows.json.gz").read_bytes()))["session"]["agent_memory"]
                report["planes"]["session"]["backends"]["agent_memory"]["rows"]=rows
                raw=(json.dumps(report,indent=2,sort_keys=True)+"\n").encode()
                assert raw==z.read("session-agent_memory.json")
                assert all(z.read(n)==(p/n).read_bytes() for n in ("files.txt","sha256.txt","execution-identity.json","lane-validation.json"))
                b=next((ROOT/"reports/benchmarks/longmemeval/longmemeval-s-retrieval-parity-v6").glob("agent_memory-session-*"))
                old=read_json(b/"report.json")
                o=json.loads(gzip.decompress((b/"report.rows.json.gz").read_bytes()))["session"]["agent_memory"]
                old_e=read_json(b/"evidence.json")
                assert all(sha((b/n).read_bytes())==old_e["files"][n] for n in ("report.json","report.rows.json.gz"))
                assert len(rows)==len(o)==len({v["question_id"] for v in rows})==500
                assert [v["question_id"] for v in rows]==[v["question_id"] for v in o]
                excluded={"ingest_seconds","recall_seconds"}
                mismatches=[x["question_id"] for x,y in zip(rows,o) if canon(strip(x,excluded))!=canon(strip(y,excluded))]
                n,c=report["planes"]["session"]["backends"]["agent_memory"],old["planes"]["session"]["backends"]["agent_memory"]
                summary_equal=canon(strip(n,{"rows","timing"}))==canon(strip(c,{"rows","timing"}))
                row.update({"backend":"agent_memory-session","query_count":500,"ordered_unique_ids_equal":True,"non_timing_equal":500-len(mismatches),"mismatched_query_ids":mismatches,"excluded_row_fields":sorted(excluded),"summary_equal_excluding_rows_and_timing":summary_equal,"raw_report_exact":True,"raw_report_sha256":sha(raw),"accepted_v6_report_sha256":old_e["files"]["report.json"],"accepted_v6_rows_sha256":old_e["files"]["report.rows.json.gz"]})
            result["rows"].append(row)
    assert len(result["rows"])==4
    assert all(row["non_timing_equal"]==row["query_count"] for row in result["rows"])
    result["declaration_binding"]={"required_lane_ids":[x["ref"] for x in read_json(ROOT/"reports/runtime/baseline-v7-declaration.json")["acceptance_evidence_required"] if x["kind"]=="lane"]}
    declaration=read_json(ROOT/"reports/runtime/baseline-v7-declaration.json")
    next(e for e in declaration["acceptance_evidence_required"] if e["kind"]=="lane" and e["ref"]=="amb-precisionmembench-retrieval-v7")["ref"]="amb-precisionmembench-retrieval-v7-scope-distinct-v1"
    data=(json.dumps(declaration,indent=2)+"\n").encode()
    changed_blob=hashlib.sha1(f"blob {len(data)}\0".encode()+data).hexdigest()
    result["declaration_binding"]["hypothetical_rebinding_blob"]=changed_blob
    result["declaration_binding"]["hypothetical_lane_digests"]={}
    for p in (ROOT/"reports/validation/v7-integration/amb-scope-distinct-successor/amb-precisionmembench-retrieval-v7-scope-distinct-v1.json",ROOT/"reference/agentmem_ref/evaluation/lanes/longmemeval-s-retrieval-parity-v7.json"):
        lane=read_json(p)
        old=lane_digest(lane)
        for row in lane["systems"]:
            posture=(row.get("configuration") or {}).get("runtime_baseline_posture")
            if posture:
                posture["declaration_blob"]=changed_blob
        result["declaration_binding"]["hypothetical_lane_digests"][lane["lane_id"]]={"frozen":old,"hypothetical_rebound":lane_digest(lane)}
    result["declaration_binding"]["method"]="in-memory only; unchanged checkout; uses existing canonical lane_digest"
    assert not git("status","--porcelain")
    return result

if __name__=="__main__":
    print(json.dumps(audit(),indent=2,sort_keys=True))

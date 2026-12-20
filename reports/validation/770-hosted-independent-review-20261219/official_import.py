from __future__ import annotations

import gzip
import hashlib
import json
import subprocess
from pathlib import Path
from zipfile import ZipFile
from agentmem_ref.evaluation.same_harness_lane import lane_digest

ROOT=Path(__file__).resolve().parent.parent/"review770-independent"
HEAD="e26964dbf61ea8b170f93a9676305486ebf3e46a"
PARENT="fa49dba511d620aef3e5a99391634c11dc975a5c"
REV="a3906c270e517fb2e777efc04163c0821d323d6a"
IMPORT_RUN=50579848255
CASES={
    "session":("50535406844",17327829975,"b997d4b8838c85a2ff25d41ffd1c89e803d4de2c4a08c954968814817d965b07"),
    "turn":("50578711582",17347131986,"d6eb588aababd23a4cd86b3b459497aedea5d47b7144af3622cfebd327ad3838"),
}

def sha(data):
    return hashlib.sha256(data).hexdigest()

def git(*args):
    return subprocess.check_output(["git","-C",str(ROOT),*args],text=True).strip()

def git_bytes(*args):
    return subprocess.check_output(["git","-C",str(ROOT),*args])

def read(p):
    return json.loads(p.read_bytes())

def main():
    assert git("rev-parse","HEAD")==HEAD and git("rev-parse","HEAD^")==PARENT and not git("status","--porcelain")
    author=git("show","-s","--format=%an <%ae>",HEAD)
    committer=git("show","-s","--format=%cn <%ce>",HEAD)
    assert author==committer=="github-actions[bot] <41898282+github-actions[bot]@users.noreply.github.com>"
    msg=git("show","-s","--format=%s",HEAD)
    assert "50535406844,50578711582" in msg
    source_paths=("reference/agentmem_ref","reports/runtime/baseline-v7-declaration.json","reports/runtime/baseline-register.json","scripts/import_longmemeval_lane_evidence.py",".github/workflows/amb-evidence-import.yml","reference/agentmem_ref/evaluation/lanes/longmemeval-s-retrieval-parity-v7.json")
    source_pins={}
    for path in source_paths:
        source_pins[path]=git("rev-parse",f"HEAD:{path}")
        assert source_pins[path]==git("rev-parse",f"{PARENT}:{path}")==git("rev-parse",f"{REV}:{path}")
    workflow=(ROOT/".github/workflows/amb-evidence-import.yml").read_text()
    assert 'python "$IMPORTER" --runs-dir "$RUNNER_TEMP/runs"' in workflow and "--no-fetch" not in workflow
    importer=(ROOT/"scripts/import_longmemeval_lane_evidence.py").read_text()
    assert 'fetch = not args.no_fetch and "input" not in fetched' in importer and 'fetched.add("input")' in importer
    assert 'for identity in sorted(runs_dir.rglob("execution-identity.json")):' in importer
    assert '"verified_by": "re-hashed from the pinned hub URL at import" if fetch else "lane record only (import ran with --no-fetch)"' in importer
    jobs=read(Path(__file__).with_name("official-import-jobs.json"))
    assert jobs["run_id"]==IMPORT_RUN and len(jobs["jobs"])==1
    job=jobs["jobs"][0]
    assert job["conclusion"]=="success" and job["status"]=="completed" and all(s["conclusion"]=="success" for s in job["steps"])
    changed=git("diff","--name-only",PARENT,HEAD).splitlines()
    expected_changes=set()
    results={}
    for plane,(run,aid,zip_sha) in CASES.items():
        d=ROOT/f"reports/benchmarks/longmemeval/longmemeval-s-retrieval-parity-v7/agent_memory-{plane}-a3906c270e51"
        relative=d.relative_to(ROOT).as_posix()
        expected_changes|={f"{relative}/evidence.json",f"{relative}/report.rows.json.gz"}
        e=read(d/"evidence.json")
        assert all(sha((d/n).read_bytes())==v for n,v in e["files"].items())
        assert set(e["files"])=={"execution-identity.json","files.txt","lane-validation.json","report.json","report.rows.json.gz","sha256.txt"}
        p=ROOT.parent/f"review770-{run}.zip"
        assert sha(p.read_bytes())==zip_sha
        with ZipFile(p) as z:
            manifest={line.split("  ",1)[1].removeprefix("./"):line.split("  ",1)[0] for line in z.read("sha256.txt").decode().splitlines()}
            assert set(manifest)==set(z.namelist())-{"sha256.txt"} and all(sha(z.read(n))==v for n,v in manifest.items())
            assert all(z.read(n)==(d/n).read_bytes() for n in ("execution-identity.json","files.txt","lane-validation.json","sha256.txt"))
            ident=json.loads(z.read("execution-identity.json"))
            assert ident==e["execution"] and str(ident["workflow_run_id"])==run and ident["agent_memory_revision"]==REV
            assert ident["declaration_blob"]==source_pins["reports/runtime/baseline-v7-declaration.json"]
            assert ident["lane_digest_sha256"]==e["lane_digest_at_execution"]==lane_digest(read(ROOT/e["lane_file"]))
            assert all(git("rev-parse",f"{REV}:{n}")==b==git("rev-parse",f"HEAD:{n}") for n,b in ident["source_blobs"].items())
            report=read(d/"report.json")
            gz=(d/"report.rows.json.gz").read_bytes()
            rows=json.loads(gzip.decompress(gz))[plane]["agent_memory"]
            assert len(rows)==len({r["question_id"] for r in rows})==500
            report["planes"][plane]["backends"]["agent_memory"]["rows"]=rows
            raw=(json.dumps(report,indent=2,sort_keys=True)+"\n").encode()
            assert raw==z.read(f"{plane}-agent_memory.json") and sha(raw)==e["raw_report"]["sha256"]
            parent_e=json.loads(git_bytes("show",f"{PARENT}:{relative}/evidence.json"))
            parent_gz=git_bytes("show",f"{PARENT}:{relative}/report.rows.json.gz")
            assert gzip.decompress(parent_gz)==gzip.decompress(gz) and sha(parent_gz)!=sha(gz)
            assert parent_e["input"]["sha256"]==e["input"]["sha256"]==ident["input_sha256"]
            assert parent_e["input"]["fixtures"]==e["input"]["fixtures"]
            changed_evidence_keys={k for k in e if e[k]!=parent_e[k]}
            assert changed_evidence_keys==({"files"} if plane=="session" else {"files","input"})
            assert e["input"]["verified_by"]==("re-hashed from the pinned hub URL at import" if plane=="session" else "lane record only (import ran with --no-fetch)")
            assert parent_e["input"]["verified_by"]=="re-hashed from the pinned hub URL at import"
            results[plane]={"run":run,"artifact_id":aid,"archive_sha256":zip_sha,"manifest_verified":manifest,"retained_files_sha256_verified":e["files"],"raw_report_sha256":sha(raw),"raw_byte_recomposition_equal_to_hosted":True,"rows":len(rows),"decompressed_rows_equal_pre_import":True,"gzip_sha_changed":True,"fixture_sha256":e["input"]["sha256"],"fixture_digest_inventory":e["input"]["fixtures"],"official_record_verified_by":e["input"]["verified_by"],"pre_official_record_verified_by":parent_e["input"]["verified_by"],"lane_digest":ident["lane_digest_sha256"],"source_pins":ident["source_blobs"]}
    assert set(changed)==expected_changes
    assert results["turn"]["fixture_digest_inventory"]==results["session"]["fixture_digest_inventory"]
    assert results["turn"]["lane_digest"]==results["session"]["lane_digest"]
    assert not git("status","--porcelain")
    return {"review_scope":"independent official import verification; no qualification acceptance or declaration modification","import_run_id":IMPORT_RUN,"job_id":job["id"],"job_steps_count":len(job["steps"]),"all_job_steps_success":True,"jobs_receipt_sha256":sha(Path(__file__).with_name("official-import-jobs.json").read_bytes()),"head":HEAD,"parent":PARENT,"commit_author":author,"committer":committer,"commit_subject":msg,"tree":git("rev-parse","HEAD^{tree}"),"executed_revision":REV,"protected_and_identity_paths_unchanged_candidate_and_parent":source_pins,"modified_paths":changed,"rows":results,"fixture_reuse_provenance":{"same_import_same_frozen_fixture":True,"workflow_passed_no_no_fetch_flag":True,"existing_importer_hashes_once_per_import_then_reuses_pinned_digest":True,"turn_provenance_string_mislabels_cached_fixture_as_explicit_no_fetch":True,"no_artifact_or_score_mutation_needed":True},"checkout_clean":True,"authority_effect":"none","acceptance":"not_granted"}

if __name__=="__main__":
    print(json.dumps(main(),sort_keys=True,indent=2))

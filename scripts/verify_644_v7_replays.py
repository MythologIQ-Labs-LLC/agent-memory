#!/usr/bin/env python3
"""Independently verify committed #644 v7 replay evidence against fixtures, runner and runtime.

    python scripts/verify_644_v7_replays.py [--reexecute] [--evidence-root DIR]

For every replay the v7 declaration requires, this checks that:

- the manifest names the replay and binds the exact report bytes;
- the fixture and runner bytes on disk equal the recorded hashes;
- the recorded runtime tree equals the tree of the recorded source commit, that commit is
  an ancestor of HEAD, or of an `evidence/*` tag or branch whose exact tree a first-parent
  commit of HEAD carries (a squash merge on a linear-history main keeps that tree, not the
  commits),
  and the working tree's runtime files equal that commit's (the
  Runtime Baseline source boundary, which excludes `reference/agentmem_ref/evaluation/**`:
  lane records and evaluation machinery committed later do not make the evidence stale);
- the report covers every fixture case exactly once, and each check corresponds to a
  fixture expectation;
- every recorded verdict, `holds` flag and observation digest recomputes from the report's
  own observations.

With `--reexecute` it runs the replay again and requires identical observations.

Verification is not acceptance. A VERIFIED replay is reproducible, untampered evidence for
an independent reviewer. v7 acceptance additionally requires that reviewer's decision,
recorded in META_LEDGER, which this tool can neither make nor infer. The evidence inventory
(`scripts/check_644_v7_replay_inventory.py`) deliberately stays BLOCKED.
Exit status: 0 when every replay is VERIFIED with verdict PASS; otherwise 1.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "reference"))
import run_644_v7_replays as runner  # noqa: E402
import run_644_v7_replays_sd as runner_sd  # noqa: E402

DECLARATION = ROOT / "reports/runtime/baseline-v7-declaration.json"
EVIDENCE_ROOT = ROOT / "reports/validation/644-v7-replays"


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=check)


# The Runtime Baseline source boundary (reports/runtime/baseline-v1-source-boundary.json).
RUNTIME_PATHSPECS = ("reference/agentmem_ref", ":(exclude)reference/agentmem_ref/evaluation/**")


def merged_by_squash(commit: str) -> str | None:
    """The `evidence/*` ref that carries ``commit`` into HEAD's first-parent history, or None.

    A squash merge onto a linear-history main records the merged tree, not the merged
    commits. The commit history is kept under an `evidence/*` tag or branch (for #836,
    branch `evidence/836-v7-candidate` at its validated head 7d3ebec3); HEAD carries it when
    a first-parent commit of HEAD has exactly that ref's tree and ``commit`` is an ancestor
    of the ref. Nothing else qualifies.
    """
    tags = git("for-each-ref", "--format=%(refname)", "refs/tags/evidence/", "refs/heads/evidence/",
               "refs/remotes/origin/evidence/", check=False)
    if tags.returncode != 0 or not tags.stdout.strip():
        return None
    first_parent_trees = set(git("log", "--first-parent", "--format=%T", "HEAD").stdout.split())
    for ref in tags.stdout.split():
        tag_tree = git("rev-parse", f"{ref}^{{tree}}", check=False)
        if tag_tree.returncode != 0 or tag_tree.stdout.strip() not in first_parent_trees:
            continue
        if git("merge-base", "--is-ancestor", commit, ref, check=False).returncode == 0:
            return ref
    return None


def runtime_changed_since(commit: str) -> bool:
    """True when the working tree's runtime files differ from ``commit``'s or are untracked."""
    changed = git("diff", "--quiet", commit, "--", *RUNTIME_PATHSPECS, check=False).returncode != 0
    untracked = git("ls-files", "--others", "--exclude-standard", "--", *RUNTIME_PATHSPECS).stdout.strip()
    return changed or bool(untracked)


def declared_replays(declaration: Path, kind: str = "replay") -> list[str]:
    record = json.loads(declaration.read_text(encoding="utf-8"))
    ids = [x["ref"] for x in record.get("acceptance_evidence_required", []) if x.get("kind") == kind]
    if not ids or len(ids) != len(set(ids)) or any("/" in i or ".." in i for i in ids):
        raise ValueError("replay declarations missing, duplicated or unsafe")
    return ids


def observations_digest(report: dict, runner=runner) -> str:
    return runner.sha256_bytes(runner.canonical(
        [{k: c[k] for k in ("id", "outcome", "checks", "recorded", "observations")} for c in report["cases"]]))


def verify_one(replay_id: str, evidence_root: Path, fixture_dir: Path, reexecute: bool, runner=runner) -> dict:
    """``runner`` is the replay family's runner module (the v7 runner by default); the #786
    security family verifies through the same logic with its own runner, fixtures and evidence."""
    problems: list[str] = []
    base = evidence_root / replay_id
    manifest_path, report_path = base / "manifest.json", base / "report.json"
    if not manifest_path.is_file() or not report_path.is_file():
        return {"replay": replay_id, "status": "MISSING", "problems": ["manifest or report absent"]}
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        report_bytes = report_path.read_bytes()
        report = json.loads(report_bytes)
    except (OSError, ValueError) as exc:
        return {"replay": replay_id, "status": "TAMPERED", "problems": [f"unreadable evidence: {type(exc).__name__}"]}
    if manifest.get("replay_id") != replay_id or report.get("replay_id") != replay_id:
        problems.append("replay identity mismatch")
    if manifest.get("report", {}).get("sha256") != runner.sha256_bytes(report_bytes):
        problems.append("report bytes do not match manifest hash")
    prov = report.get("provenance", {})
    fixture_path = fixture_dir / f"{replay_id}.json"
    if not fixture_path.is_file():
        problems.append("fixture absent")
        fixture = {"cases": []}
    else:
        fixture_sha = runner.sha256_file(fixture_path)
        fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
        if fixture_sha != prov.get("fixture", {}).get("sha256") or fixture_sha != manifest.get("fixture", {}).get("sha256"):
            problems.append("fixture bytes differ from the recorded fixture hash")
    runner_sha = runner.sha256_file(Path(runner.__file__).resolve())
    if runner_sha != prov.get("runner", {}).get("sha256") or runner_sha != manifest.get("runner", {}).get("sha256"):
        problems.append("runner bytes differ from the recorded runner hash")
    commit, tree = prov.get("source_commit", ""), prov.get("runtime_tree", "")
    if manifest.get("source_commit") != commit or manifest.get("runtime_tree") != tree:
        problems.append("manifest and report provenance disagree")
    recorded_tree = git("rev-parse", f"{commit}:reference/agentmem_ref", check=False)
    if recorded_tree.returncode != 0 or recorded_tree.stdout.strip() != tree:
        problems.append("recorded source commit does not carry the recorded runtime tree")
    if git("merge-base", "--is-ancestor", commit, "HEAD", check=False).returncode != 0 and merged_by_squash(commit) is None:
        problems.append("recorded source commit is not an ancestor of HEAD")
    stale = runtime_changed_since(commit)
    # Report internal consistency against the frozen fixture.
    fixture_cases = {c["id"]: c for c in fixture.get("cases", [])}
    report_cases = report.get("cases", [])
    ids = [c.get("id") for c in report_cases]
    if sorted(ids) != sorted(fixture_cases) or len(ids) != len(set(ids)):
        problems.append("report cases differ from fixture cases")
    for case in report_cases:
        spec = fixture_cases.get(case.get("id"))
        if spec is None:
            continue
        if case.get("outcome") != "error":
            expected = {k: v for k, v in spec["expect"].items()}
            got = {c["observable"]: c["matcher"] for c in case.get("checks", [])}
            if got != expected:
                problems.append(f"{case['id']}: checks do not match fixture expectations")
            for check in case.get("checks", []):
                if check["observable"] in case.get("observations", {}) and case["observations"][check["observable"]] != check["observed"]:
                    problems.append(f"{case['id']}: check observation differs from recorded observation")
                if runner.match(check["matcher"], check["observed"]) != check["holds"]:
                    problems.append(f"{case['id']}: recorded 'holds' does not recompute")
            outcome = "pass" if all(c["holds"] for c in case.get("checks", [])) else "fail"
            if case.get("outcome") != outcome:
                problems.append(f"{case['id']}: outcome does not recompute")
    if observations_digest(report, runner) != report.get("observations_sha256") or report.get("observations_sha256") != manifest.get("observations_sha256"):
        problems.append("observations digest does not recompute")
    any_fail = any(c.get("outcome") != "pass" for c in report_cases)
    expected_verdict = "FAIL" if any_fail else ("BLOCKED" if prov.get("dirty_paths") else "PASS")
    if report.get("verdict") != expected_verdict or manifest.get("verdict") != expected_verdict:
        problems.append(f"verdict does not recompute (expected {expected_verdict})")
    if reexecute and not problems:
        with tempfile.TemporaryDirectory():
            again = runner.run_replay(replay_id, fixture_dir=fixture_dir, allow_dirty=True)
        if again["observations_sha256"] != report.get("observations_sha256"):
            problems.append("re-execution produced different observations")
    if problems:
        status = "TAMPERED"
    elif stale:
        status = "STALE"
        problems.append("runtime files differ from the evidence source commit")
    else:
        status = "VERIFIED"
    return {"replay": replay_id, "status": status, "verdict": report.get("verdict"), "problems": problems,
            "reexecuted": bool(reexecute and status == "VERIFIED")}


def runner_for(replay_id: str, evidence_root: Path, default=runner):
    """The runner a family's evidence was recorded with, chosen from a fixed allowlist.

    The candidates are the frozen ``run_644_v7_replays.py``, and, for the families it executes,
    ``run_644_v7_replays_sd.py``, the same frozen fixture on a ``scope_distinct_v1`` store (v7
    integration). The chosen runner's bytes are still compared with the hash the evidence recorded,
    so naming the other runner cannot make evidence verify; it only selects which exact bytes it
    must match. A caller that passes its own runner (the #786 verifier) is never redirected."""
    if default is not runner:
        return default
    try:
        recorded = json.loads((evidence_root / replay_id / "manifest.json").read_text(encoding="utf-8"))["runner"]["path"]
    except (OSError, ValueError, KeyError, TypeError):
        return default
    if replay_id in runner_sd.REPLAYS and recorded == "reference/run_644_v7_replays_sd.py":
        return runner_sd
    return default


def verify(evidence_root: Path = EVIDENCE_ROOT, declaration: Path = DECLARATION,
           fixture_dir: Path = runner.FIXTURE_DIR, reexecute: bool = False, *, runner=runner, kind: str = "replay") -> dict:
    rows = [verify_one(r, evidence_root, fixture_dir, reexecute, runner_for(r, evidence_root, runner))
            for r in declared_replays(declaration, kind)]
    complete = all(r["status"] == "VERIFIED" and r["verdict"] == "PASS" for r in rows)
    return {"replays": rows, "evidence_verified": complete,
            "acceptance": "NOT GRANTED: requires an independent reviewer's decision recorded in META_LEDGER"}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--evidence-root", type=Path, default=EVIDENCE_ROOT)
    parser.add_argument("--declaration", type=Path, default=DECLARATION)
    parser.add_argument("--reexecute", action="store_true")
    args = parser.parse_args(argv)
    result = verify(args.evidence_root, args.declaration, reexecute=args.reexecute)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["evidence_verified"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

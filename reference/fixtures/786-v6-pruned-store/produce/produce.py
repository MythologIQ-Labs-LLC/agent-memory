#!/usr/bin/env python3
"""Produce the byte-frozen v6-era store with a pruned memory (Codex review on #836).

Usage: ``python3 produce.py <02204983 checkout>/reference <fixture dir>``

``store``: open with the pre-v7 runtime, remember one fact, forget it (pruning), close.
The pruned tombstone is written before tombstones recorded a ``state_version``; that is the
shape a later ``permanent_deletion`` escalation has to accept.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import subprocess
import sys
import textwrap
from pathlib import Path

TENANT = "tenant:786-v6"
SCOPE = "project:786-v6"

WRITER = textwrap.dedent(
    """
    import sys
    sys.path.insert(0, sys.argv[1])
    from agentmem_ref import AgentMemory
    m = AgentMemory.open(sys.argv[2], tenant=%r, actor_id="agent:legacy", scope=%r, purpose="786 v6 pruned store")
    assert m.remember("memory:deploy", "The deploy window is Thursday.")["committed"]
    assert m.forget("memory:deploy")["committed"]
    m.close()
    """
) % (TENANT, SCOPE)


def main(reference: str, out: str) -> None:
    out_dir = Path(out)
    store = out_dir / "store"
    if store.exists():
        shutil.rmtree(store)
    subprocess.run([sys.executable, "-I", "-c", WRITER, reference, str(store)], check=True)
    revision = subprocess.run(["git", "-C", reference, "rev-parse", "HEAD"], capture_output=True, text=True,
                              check=True).stdout.strip()
    files = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(store.iterdir()) if p.is_file()}
    manifest = {
        "note": "Consumers copy the store before opening it (a generation may be published).",
        "owning_issue": 786,
        "produced_by": {
            "how": "python3 produce/produce.py <checkout>/reference <fixture dir>",
            "python": ".".join(map(str, sys.version_info[:3])),
            "revision": revision,
            "sqlite": sqlite3.sqlite_version,
        },
        "scope": SCOPE,
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "status": "frozen",
        "stores": {"store": {"files": files}},
        "tenant": TENANT,
    }
    (out_dir / "MANIFEST.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])

"""Execute the hosted lane's actual inventory step against disposable files."""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(shutil.which("bash") and shutil.which("sha256sum"), "Ubuntu workflow shell tools required")
class LaneWorkflowInventoryTests(unittest.TestCase):
    def test_inventory_binds_listing_and_payloads_without_self_hash(self):
        for workflow, output_name in (
            ("amb-competitive.yml", "amb-output"),
            ("longmemeval-competitive.yml", "lme-output"),
        ):
            data = yaml.safe_load((ROOT / ".github" / "workflows" / workflow).read_text(encoding="utf-8"))
            step = next(step for step in data["jobs"]["evaluate"]["steps"] if step.get("name") == "Inventory raw evidence")
            upload = next(step for step in data["jobs"]["evaluate"]["steps"] if step.get("uses", "").startswith("actions/upload-artifact@"))
            self.assertIs(upload["with"]["include-hidden-files"], False)
            for stale in (False, True):
                with self.subTest(workflow=workflow, stale=stale), tempfile.TemporaryDirectory() as temp:
                    output = Path(temp) / output_name
                    output.mkdir()
                    (output / "nested").mkdir()
                    (output / "execution-identity.json").write_bytes(b"{}\n")
                    (output / "nested" / "report.json").write_bytes(b"{\"cases\":77}\n")
                    # GitHub's upload step excludes hidden files by default. Do not
                    # inventory a lock file or a hidden directory's contents that
                    # will be absent from the downloaded archive.
                    (output / "nested" / ".lock").write_bytes(b"transient\n")
                    (output / ".cache").mkdir()
                    (output / ".cache" / "scratch").write_bytes(b"not uploaded\n")
                    if stale:
                        (output / "files.txt").write_bytes(b"stale listing\n")
                        (output / "sha256.txt").write_bytes(b"stale checksums\n")

                    subprocess.run(["bash", "-c", step["run"]], check=True,
                                   env={**os.environ, "RUNNER_TEMP": temp}, capture_output=True)
                    expected = ["./execution-identity.json", "./files.txt", "./nested/report.json"]
                    listing = (output / "files.txt").read_text(encoding="utf-8").splitlines()
                    self.assertEqual(listing, expected)
                    actual = {}
                    for line in (output / "sha256.txt").read_text(encoding="utf-8").splitlines():
                        digest, name = line.split("  ", 1)
                        self.assertNotIn(name, actual)
                        actual[name] = digest
                    self.assertEqual(actual, {name: hashlib.sha256((output / name).read_bytes()).hexdigest()
                                              for name in expected})


if __name__ == "__main__":
    unittest.main()

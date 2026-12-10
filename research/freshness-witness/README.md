# Freshness-witness research (AGMI erasure and rollback track, #855 / #574 / #668)

Exploratory research artifacts. Nothing in this directory is part of the protected runtime, changes any
default, or constitutes accepted qualification. Evidence class for everything here is
`exploratory_research_prototype` with `authority_effect: none`.

Runtime under study: Frozen Runtime Baseline v6, `e98e6e7b776aa2dd680e84f3ed4773ad2afa4ae1`, exercised only
through the public facade (`AgentMemory.open / remember / recall / forget / history / posture / close`).
Benchmark under study: AGMI 0.7.1 (`tech4biz-yasha/agmi`, tag `v0.7.1` = `0c419758ca7f740d5b9fada1a2516c60dc464b9f`, MIT).

## Documents

| File | Phase | Content |
|---|---|---|
| [01-erasure-qualification-and-agmi-reproduction.md](01-erasure-qualification-and-agmi-reproduction.md) | 1, 2 | Public-facade erasure probe receipts, the T10 landing-guard finding, independent T1–T9 reproduction, 736-check report verification, posture matrix validation |
| [02-comparative-integrity-architectures.md](02-comparative-integrity-architectures.md) | 3 | Source-level comparison of five peer implementations against Agent Memory's integrity mechanisms, with graded evidence |
| [03-witness-prototype-experiments.md](03-witness-prototype-experiments.md) | 4 | Prototype design, the adversarial matrix (17 scenarios × 4 placements), defects found and remediated, measured latency, storage and recovery |
| [04-adversarial-review-and-recommendation.md](04-adversarial-review-and-recommendation.md) | 5 | Guarantees established, attacker capabilities outside the boundary, relationship to #821, complexity, recommendation |

## Code

| File | Purpose |
|---|---|
| `witness_prototype.py` | Disposable freshness witness: HMAC-chained append-only commitment log beside a store, file or SQLite backend, four placements (`none`, `in_store`, `out_file`, `out_sqlite`), bounded roll-forward, degraded read-only policy, synthetic authorized restore |
| `experiments.py` | The adversarial matrix (`s0`–`s11`), spawning real processes for concurrency; writes a JSON receipt |
| `agmi_witness_adapter.py` | Exploratory AGMI 0.7.1 T1–T10 rows for the four placements; **not** an official AGMI qualification |
| `bench.py` | Latency (p50/p95), witness storage per generation and roll-forward recovery time per placement |
| `test_witness_regressions.py` | 53 pytest regressions encoding the observed matrix, including the two defects found in run 1 |

The sibling probe `scripts/probe_agmi_public_erasure_v2.py` (revision 2 of `scripts/probe_agmi_public_erasure.py`,
which is kept unchanged) records raw-row, tombstone, generation and landing-guard evidence for the two public
erasure paths.

## Reproducing

All runs used a clean detached worktree of v6 (verified clean with `git status --porcelain --ignored` before
and after every run) and the pinned dependencies from `reference/requirements.txt` (`jsonschema 4.26.0`,
`cryptography 50.0.1`, `agent-manifest 0.12.0`, `agentrust-trace 0.10.0`, `rfc8785 0.1.4`, `PyYAML 6.0.3`),
Python 3.13.18, SQLite 3.53.1, Linux x86_64. `pytest 9.2.0` was added for the regression suite only. Exact
freezes are in `reports/research/freshness-witness/environment/`.

```bash
V6=/path/to/clean/v6/checkout            # at e98e6e7b…, clean
python -B experiments.py --runtime-root "$V6" --output fw-experiments.json
python -B bench.py --runtime-root "$V6" --output fw-bench.json --n 40
FW_RUNTIME_ROOT="$V6" python -B -m pytest -q -p no:cacheprovider test_witness_regressions.py
# AGMI rows need agmi 0.7.1 (editable from the git tag) plus the v6 package in one environment:
python -B agmi_witness_adapter.py --output fw-agmi-witness-rows.json
python -B ../../scripts/probe_agmi_public_erasure_v2.py --runtime-root "$V6" --output probe-v2.json
```

`-B` matters: spawned worker processes would otherwise write bytecode caches into the frozen checkout.

## Evidence

Raw receipts, logs, environment records and the five peer source audits are preserved under
`reports/research/freshness-witness/` with a SHA-256 manifest (`MANIFEST.json`) and provenance notes.

## Attribution and licences

AGMI is MIT-licensed (Yasha Khandelwal). The adapter in `agmi_witness_adapter.py` subclasses AGMI's own
`AgentMemoryAdapter` and imports its attack set unchanged; no upstream file is copied or modified. Peer
implementations were read, not redistributed: WhiteMagic Memory Crystals (MIT), ExactMemory / Recallspection
(LICENSE file is Apache-2.0 text while README and pyproject declare AGPL-3.0; see document 02), Verax
`@verax-ai/body` (Apache-2.0), Surgical DevOps G7 (MIT), NetOps Copilot (MIT).

# Freshness-witness research evidence (#855 / #574 / #668)

Raw receipts for the exploratory research track documented in `research/freshness-witness/`. Evidence
class: `exploratory_research_prototype` / `exploratory_public_facade_probe` / `independent_external_benchmark`
as stamped inside each receipt. Authority effect: none. This directory is not accepted qualification and
does not supersede `reports/gauntlet/agmi-agent-memory-v1/`.

## Identity

| Item | Value |
|---|---|
| Runtime exercised | Frozen Runtime Baseline v6 `e98e6e7b776aa2dd680e84f3ed4773ad2afa4ae1`, clean detached worktree, verified clean after every run |
| AGMI | 0.7.1, tag `v0.7.1` = `0c419758ca7f740d5b9fada1a2516c60dc464b9f` (editable install from the tag); PyPI sdist sha256 `9302bb6b82577e193f3282737b7f20110c87c69ef1aa10f262292fd5cd2abe09` |
| Reference reader | `agent-evidence-vectors==0.36.3` |
| Host | Linux 6.18.44 x86_64, 4 vCPU, CPython 3.13.18, SQLite 3.53.1 (`environment/environment.json`) |
| Research branch HEAD at start | `abbbe3ac74a12a1d946a5c81f43f143716dd2261` |

## Layout

- `receipts/` — JSON and text outputs exactly as produced by the scripts in `research/freshness-witness/`
  and `scripts/probe_agmi_public_erasure{,_v2}.py`. `*-run1`, `*-run2`, `*-run3` are successive runs; the
  prototype defects remediated between runs are described in `research/freshness-witness/03-…md §4`.
  `t10-wiring-experiment-v1-stdout.txt` is a mixed stdout capture (not pure JSON) of the first T10 wiring
  attempt; v2 and v3 are JSON.
- `peer-audits/` — condensed read-only source audits of the five peer implementations with file:line
  citations, spot-checked against the pinned checkouts named in `environment/environment.json`. They
  paraphrase; they do not redistribute upstream source.
- `environment/` — platform record and `pip freeze` of each virtual environment used.
- `MANIFEST.json` — SHA-256 of every file in this directory except itself.

## Reproduction

See `research/freshness-witness/README.md`.

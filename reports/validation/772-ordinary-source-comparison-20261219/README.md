# #772 ordinary served-memory quality comparison (local evidence, not acceptance)

Two clean, exact source revisions, one clean approved #771 evaluator, and a preselected set of ordinary synthetic task-quality questions. This is a bounded source comparison, not publication, security qualification, issue closure, or hosted acceptance. No runtime, scorer, frozen corpus, labels, or benchmark workflow was changed.

## Exact identities

| Source | Commit | agentmem_ref package tree / script blob |
|---|---|---|
| Main | `02204983b9889bdecde46cd4aead370b2e0712b9` | `159cfdad96259153940377dbcd84b7d47a6987a6` |
| v7 | `a3906c270e517fb2e777efc04163c0821d323d6a` | `975b09412b096a9eac4a92478e7d3a39700ba5d9` |
| Approved v3 evaluator | `9961067d020c4f1a1817f222f5a29af76884b4b2` | `scripts/served_memory_v3.py` = `3b6f7cf23c5d4c49d8ef33880c03c8d92f479e97` |

The scorer is `scripts/score_served_memory_quality.py` blob `6721e34896a6b5283d76626c39b671e9329fbd8e`; lifecycle runner `83137f35ffc0299c682bac0989f1fc1425864fed`; qualifier `7e37109f7b94fb89d6158833491fc04b7585167c`. Manifests record each loaded composition-module blob separately, and the unmodified approved `qualify_v3` verified the provenance against the Git objects.

Frozen source inputs: `7bfcd25b85c6bc9ddaaf2ab694666406bd9143b5` at `reports/validation/771-lifecycle-v3-provenance/holdouts/{halcyon,cedarline}-v1.1-at-20261012T12Z.v3.json`. Gold: Halcyon `04543a79dbf3774e2d3381690fe4212cfe955614:reports/validation/771-cloud-qualification/holdout/halcyon-holdout-v1-gold.json`; Cedarline `32404f7e0c800110cf7a72ba128479afc8bf0d83:reference/fixtures/evaluation/cedarline-independent-v1.1-gold.json`.

Before executing either runtime, `preregistration.json` recorded the selection and source/subset hashes. The only input transformation was select the listed `queries` and gold `cases` by ID in original order, serialize with `json.dumps(doc, sort_keys=True, indent=2) + "\n"`. Original full event context, all selected queries and selected gold cases were unchanged; ordinary category selection excluded security-oriented and other out-of-scope cases. The source data were not copied into this branch. Selection is not a new holdout.

## Execution

From the clean evaluator checkout, ran `scripts/served_memory_v3.py run` once per (corpus, runtime), `--backend composed-multiroute`, fixed original v3 reference time `2026-10-12T12:00:00Z`, separate fresh stores, exact runtime-root and recorded subset input; used approved `served_memory_v3.qualify_v3(inputs, gold, manifest, repo=evaluator_root)` for each manifest. All four runs and qualifiers completed. All three checkouts were verified clean before and after. The initial attempt to call the older qualifier CLI correctly rejected a v3 input; no score was written, and qualification then used the approved v3 entry point without changing code or rerunning that retrieval.

Shared Python 3.12.16 environment and package inventory in `environment.txt`. A known caveat: the main revision's reference requirements specify PyYAML 6.0.4, while v7 and this shared local environment specify 6.0.3. This is a source-only controlled comparison, not a claim of full pinned-main environment qualification.

## Results (main = v7)

| Corpus | Ordinary queries | Exact returned-ID parity | Top1 critical | All critical | Top1 relevant |
|---|---:|---:|---:|---:|---:|
| Halcyon | 21 | 21/21 | 12/20 | 18/20 | 16/20 |
| Cedarline | 19 | 19/19 | 12/18 | 13/18 | 16/18 |

The full ordered returned-ID lists and every approved per-case scorer record were identical at both revisions for all 40 selected questions. Current-intent all-critical coverage is 7/8 answerable Halcyon and 5/7 answerable Cedarline; historical is 3/4 and 4/6. See `comparison.json` for all intent strata, P1/P2 values, and full raw scorer report digests. The manifests are unmodified runner output; ordinary-quality reports explicitly project P1/P2 and ordinary per-case utility from the unmodified scorer for this bounded evaluation only. This is not a P0 or security qualification.

Each corpus had one selected ordinary question without a safe answer; both revisions delivered context (3 and 2 items respectively). Actual answer abstention remains **not measured** by this retrieval-only scorer. Both revisions' quality is imperfect. Equal results show no observed regression on this specific selection at this instant; they do not show adequate general quality, prove #771 or #772 acceptance, or replace a full reviewed qualification. The v3 identity records are unkeyed; independent replay remains the evidence control. No Actions, full benchmark or external model calls were run.

# #597 canonical representation diagnostic (2026-12-19)

## Independently frozen evaluator

Source: `af759795c69a09bba1604b4cc4c979050fc7b2ce`.
Tree: `342d3b0375fe008b238e8b22c5b23c32ce6b0383`.
Published and fetched before any comparative score under the new rubric.
The runtime subtree `77b4ec651d103e9b74a1e002bb06b4d142eb7bd6` is unchanged
relative to its parent candidate. Sixteen synthetic tests and 59 existing
proposition evaluator/acceptance/link tests passed on that exact clean tree.
Both runs independently replayed to byte-identical reports.

Rubric SHA-256: `28a11c07fa36220c76974c57b9569d9e3d5dfea597461e3d952e3f71abbf8391`.
Evaluator SHA-256: `d3ced53c340e0174694fa2bb7cbcd711625f0271ee3f5c3e3d2b290fef843ec7`.
Gold manifest SHA-256: `2c856003793cb7d4f70d61ed8ff268b76d8e60bc3b0b6a76b844d43ee79b704a`.
Accepted source SHA-256: `bb336e72281b64dbdd090447194a67f0638b820a4adb18f1463d24c77859aec7`.
Sample SHA-256: `b1957ca4ff95c3b8a227b8b75f74327911172305cf770c927d56091e7fedd8d3`.
No gold, alias, runtime, or existing scorer changes.

## Prediction and report provenance

| Input | Runtime source | Prediction bytes SHA-256 |
|---|---|---|
| Predecessor | `8ee89f5969ca0f792193a4a5a48eb31954a8ccf8` | `c4e4f678b12cef36897e138508891fabcd83197fb96dd0adfeb963d04fe2b187` |
| Candidate | `a12deda77a0e7dcb4fc28786c53a9445f2a3d395` | `0a7aef0affc28674ce43edfca8cba14d002b2dc1d3a5c8c9a5a3c4c56f614fc9` |

Inputs are the existing raw prediction artifacts from the prior #594
strict-score runs, not newly fitted or edited predictions. The sidecar
validates the accepted gold and sample and does not invoke runtime.
Uncompressed report SHA-256:
- predecessor: `0037c7b8bb3c1e6c38ff6611b70872ff5bdea2e1bc033fb6d2639419554c1e1b`
- candidate: `981ac8ecf694bd53073aba2ce29050c79bc10c9e2ac268829c5ae9e3284722fc`

## Result

| Count | Part R predecessor | Part R candidate | All-items predecessor | All-items candidate |
|---|---:|---:|---:|---:|
| Evaluated | 100 | 100 | 268 | 268 |
| Observed predicted known | 32 | 32 | 86 | 86 |
| Known-known pairs | 25 | 25 | 60 | 60 |
| Literal triple matches | 0 | 0 | 0 | 0 |
| Canonical representation matches | 0 | 0 | 0 | 0 |
| False known | 7 | 7 | 26 | 26 |
| Malformed-property review candidates | 1 | 0 | 2 | 0 |
| Morphology review candidates | 1 | 1 | 4 | 4 |
| Unresolved property | 23 | 24 | 54 | 56 |
| Value bleed candidates | 3 | 4 | 13 | 14 |

Diagnostics can overlap, and all-item pooling is not a population estimate.
The lexical boundary correction removes malformed property candidates but
does not demonstrate a new correct semantic triple. Candidate extraction
remains substantially incomplete. The original strict #594 score
remains unchanged and is not supplanted by this report.

**Gate not met:** semantic equivalence score is deliberately null on both
runs; independent approved equivalence/adjudication criteria are needed.
Do not fit an alias table to measured benchmark failures. #597 remains open.

## Replay

Use the exact evaluator source above, the original prediction artifacts
generated deterministically by the respective runtime revisions, and:

```bash
PYTHONPATH=reference python -m unittest discover -s reference/tests -p test_597_canonical_conformance.py -v
PYTHONPATH=reference python -m unittest discover -s reference/tests -p 'test_proposition*.py' -q
PYTHONPATH=reference python reference/run_proposition_semantics_canonical_score.py \
    --predictions PATH_TO_ORIGINAL_PREDICTIONS \
    --prediction-source-revision EXACT_RUNTIME_REVISION \
    --output /tmp/canonical-conformance.json
```

The attached gzip files carry complete partitioned reports including all
item-level diagnostics; decompress before checking the report digests.

# #850 synthetic chunking qualification: bounded comparative result

**Decision: advance hierarchical, table-aware segmentation with ordinary BM25 body ranking as an evaluation candidate, not a production policy.** No default runtime change. Do not make heading-only routing the default: it lost three otherwise answerable tasks in the same corpus. Do not mark #850 complete; learned semantic chunking, an agentic LLM segmentation lane, and additional modalities remain unmeasured.

## Identity and execution

- Main source: `02204983b9889bdecde46cd4aead370b2e0712b9`. The protected reference runtime tree is `159cfdad96259153940377dbcd84b7d47a6987a6` and remains byte-identical; no runtime, workflows, published baseline/register or frozen v7 changes.
- Frozen corpus/protocol (committed before comparator execution): `e7260c263048a856c27f7878c806ec1995fe4a3c`. Corpus SHA-256: `818003d089c16d9cddba951cb5bf517bc373ccaad2c2f7720efe4d17a1c2bb8e`; [protocol](../../../reference/fixtures/850-chunking/PROTOCOL.md). Eight original synthetic Markdown documents, 18 answerable queries, source-span gold groups. Author-designed rather than independently authored holdout; no external dataset tuning.
- Exact executed comparator/tests: `b45bdad866627b8ae07e8356b771db72d862da31`. [Comparator](../../../reference/evaluate_rag_chunking_850.py), [nine independent unit tests](../../../reference/tests/test_850_rag_chunking.py). The unchanged main ranking implementation is used only for lexical BM25 over synthetic pre-admitted chunks; no governance or admission exercise.
- Python 3.12.16, isolated installed package environment shared with v7 qualification, main pins jsonschema 4.26.0, cryptography 50.0.2, agent-manifest 0.12.0, agentrust-trace 0.10.0 and rfc8785 0.1.4 present. PyYAML 6.0.3 (main currently pins 6.0.4) is not used by this comparator. This is not a full pinned main runtime qualification.
- All nine isolated tests passed, including header+row integrity, explicit oversize/ragged table rejection, heading-path replacement, same-chunk provenance, overlap coverage and strict return budget. Two comparative executions under PYTHONHASHSEED=1 and 4242 were byte-identical. Results SHA-256: `65dee97ca975ca83aa6ef76b189981d2dd7163900bddd6d9069797bf50415dcd`. No CI minutes or paid inference used.

## Measured results

Equal upper bounds for eligible strategies: 50 whitespace words/chunk, 120 words/context, and three returned chunks. Exact gold requires every source span in a group to appear together in a returned chunk; tables require header+requested row. Precision is the macro fraction of returned chunks that contain at least one complete required group, **not** token-level precision or generated-answer accuracy.

| Candidate | Group recall | Answer-bearing chunk precision | Fully covered queries | Table questions covered | Rank-one group recall | Indexed chunks / words | Mean returned words |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Fixed overlap | 0.4444 | 0.1759 | 8/18 | 0/6 | 0.3056 | 35 / 1544 | 112.3 |
| Recursive | 0.6111 | 0.2222 | 11/18 | 0/6 | 0.4167 | 35 / 1220 | 103.6 |
| Lexical-cohesion proxy | 0.3611 | 0.1296 | 6/18 | 0/6 | 0.0556 | 142 / 1220 | 23.8 |
| Hierarchical/table-aware + body BM25 | 1.0000 | 0.3611 | 18/18 | 6/6 | 0.8611 | 39 / 1461 | 108.7 |
| Hierarchical + heading-first navigation | 0.8333 | 0.2778 | 15/18 | 6/6 | 0.2778 | 39 / 1461 | 107.7 |
| Whole document (unbudgeted diagnostic, not eligible) | 1.0000 | 0.3519 | 18/18 | 6/6 | 0.9722 | 8 / 1220 | 457.9 |

The hierarchical/body lane improves each frozen decision metric relative to fixed overlap; it does not improve every conceivable objective and does not prove a deployment-quality default. Heading-first navigation fails q15, q16 and q17, which ask about the two Bramble organizations with repeated section names. Structure-aware navigation is valuable as an opt-in route, but it should not override content relevance by default. The lexical-cohesion proxy over-segments and uses little context; its failure is **not** evidence against learned semantic segmentation. Whole-document retrieval is unbudgeted and illustrates context cost, not a comparable winner.

## Table handling decision

Conventional synthetic Markdown pipe tables alone were measured. Hierarchical/table-aware chunks retain a source-backed heading path, exact header and separator, and one or more complete contiguous rows. The budget counts repeated headers/headings. Neither an oversized header+row nor ragged/escaped-pipe/unparsed table is silently chopped: the comparator rejects unsupported shapes; this is an evaluation rule, not a runtime refusal policy.

| Candidate | Complete row occurrences | Complete rows missing their source header | Partial row occurrences |
| --- | ---: | ---: | ---: |
| Fixed overlap | 33 | 29 | 9 |
| Recursive | 28 | 28 | 0 |
| Lexical-cohesion proxy | 28 | 28 | 0 |
| Hierarchical/table-aware | 28 | 0 | 0 |

A complete row without its header is an incomplete evidence group, even when retrieval sees the right numeric value. Overlapping row occurrences do not increase required-group recall, and duplicated tokens incur budget. These results justify further qualification of an atomic header+row representation with stable source spans. They do not justify broad treatment of HTML/WYSIWYG, spanning cells, long per-cell content or arbitrary Markdown as parsed tables.

## Unresolved acceptance

The source is main's lexical ranker, not an operational RAG document-ingestion path. The repository's reference runtime has no qualified native document chunker or Markdown substrate navigation path; this code is a standalone evaluation artifact and must not be read as a runtime architecture claim. Real externally sourced corpus/scale, learned semantic embeddings, image/OCR/audio-specific chunking and LLM-agentic segmentation remain unmeasured. The decision covers the tested text/table subset only; keep #850 open until the intended broader strategy matrix is resolved and an independent corpus is frozen. No published benchmark or accepted runtime evidence has been changed.

## Reproduce

From the exact comparator revision:

```sh
PYTHONPATH=reference python -m unittest discover -s reference/tests -p 'test_850_rag_chunking.py' -v
PYTHONHASHSEED=1 PYTHONPATH=reference python reference/evaluate_rag_chunking_850.py --output /tmp/850-score-1.json
PYTHONHASHSEED=4242 PYTHONPATH=reference python reference/evaluate_rag_chunking_850.py --output /tmp/850-score-4242.json
cmp /tmp/850-score-1.json /tmp/850-score-4242.json
sha256sum /tmp/850-score-1.json
```

See [results.json](results.json) for exact per-family metrics, individual query outcomes, returned chunk IDs and integrity counts, and [unit-tests.log](unit-tests.log) for the test execution.

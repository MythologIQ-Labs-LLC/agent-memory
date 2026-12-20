# Frozen synthetic chunking profile v1 (#850)

Purpose: bounded model-free document retrieval diagnostic, not a qualification of the governed runtime, a scored benchmark lane, or a Markdown substrate. The eight synthetic documents and 18 answerable queries use literal provenance snippets authored independently of candidate chunk output. Freeze before running the comparator; no parameter or gold adjustment after the results. Profile includes semantically overlapping organizations/headings, paragraph facts, compound questions, tables with ambiguous numeric cells, and one two-document question.

Budget fixed in advance: maximum 50 whitespace tokens per rendered chunk (including any duplicated headings/table header); overlapping fixed windows step by 38 tokens; returned context maximum 120 whitespace tokens and at most three chunks. No paid inference. All chunks are synthetic pre-admitted evidence. Use unchanged exact-main admitted-set Okapi BM25 for chunk ranking, positive scores only, deterministic chunk ID tie order. The separate heading-navigation experiment uses positive lexical heading scores to prioritize sections before body BM25; it is a distinct routing policy, not a pure chunk-boundary comparison. If the next divisible unit will exceed budget, skip it rather than truncating returned context.

Strategies:
- Whole-document reference: explicit unbudgeted diagnostic only, excluded from comparative selection (not an eligible chunk budget).
- Fixed-size windows with overlap.
- Recursive paragraph, then sentence, then bounded nonoverlapping token windows for overlong sentences.
- Lightweight semantic proxy: adjacent lexical Jaccard over alphanumeric tokens minus a fixed common stopword list, split if similarity below 0.15 or budget; no embeddings or semantic-model claim.
- Hierarchical: heading path copied as source-backed metadata into each section's chunk; recursive subdivision within the section; table-aware grouping that repeats the exact header+separator with contiguous complete rows, under the same rendered budget. An oversized header or row is unsupported and must fail explicitly, never omit cells or silently truncate.
- Hierarchical heading-navigation: same chunks as hierarchical with lexical heading routing.
- Modalities: tables tested by hierarchical table-aware segmentation; images, OCR, audio, and standalone multimodal chunkers not measured.
- LLM agentic chunking and learned semantic embeddings are not run.

Each required evidence group consists of literal snippet(s) from one specified document. Groups must be found intact in the same returned chunk with exact source-span containment, including the header and requested table row. A query's required-group recall is covered groups / required groups. Report macro recall, macro answer-bearing chunk precision (chunks carrying at least one complete required group / returned chunks; empty is zero), fraction of queries covering every group, rank-one group coverage, family-level metrics, table success and table integrity, individual query scores, returned context words, indexed words/chunks and unmeasured lanes. Repeated overlapping chunks cannot increase group recall, and context budget counts duplicated tokens. This is not generated-answer scoring, latency evidence, personalized data, or an assertion that any chunker is ready for governed admission.

Table integrity: each chunk containing a complete table body row must include the table's complete source header; also separately count table chunks containing partial row fragments. Table rule must preserve intact source header+row relations or explicitly decline overlong/unparsed tables. Do not generalize pipe-table handling to arbitrary markup.

The decision rule is Pareto-aware, not a weighted score: if no candidate improves full-query coverage and table coverage without sacrificing macro evidence recall or precision versus fixed overlap, do not declare a universally preferred chunker. Even otherwise, recommend only the bounded synthetic strategy as a candidate for independent real-corpus qualification. Any split/measurement flaw is reported before additional freeze/replay; the v1 gold stays immutable.

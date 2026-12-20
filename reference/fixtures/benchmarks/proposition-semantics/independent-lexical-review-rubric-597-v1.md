# Independent lexical review and contextual adjudication rubric (#597)

**Status:** review evidence only; semantic-equivalence conformance not measured.

## Independence and source freeze

This evaluator and challenge cases were developed from the existing diagnostic-only evaluator at commit `af759795c69a09bba1604b4cc4c979050fc7b2ce`, the external WordNet source below, and entirely invented examples. No benchmark gold labels, aliases, predictions, issue description, or prior scoring/failure examples were inspected during development. The established legacy and canonical evaluators, runtime, accepted gold, and prior scoring semantics are unchanged. The synthetic corpus is a mechanism challenge, not a representative accuracy sample. No benchmark label motivated an exception or lexical rule.

## External, general lexical evidence

- Princeton University, WordNet release 3.0, database archive: <https://wordnetcode.princeton.edu/3.0/WordNet-3.0.tar.gz>. SHA-256: `640db279c949a88f61f851dd54ebbb22d003f8b90b85267042ef85a3781d3a52`.
- WordNet background and overview: <https://wordnet.princeton.edu/>; package reference: <https://wordnet.princeton.edu/documentation/wnpkgs7wn>; database format reference: <https://wordnet.princeton.edu/documentation/wndb5wn>.
- Morphy detachment/exception documentation: <https://wordnet.princeton.edu/documentation/morphy7wn>; limitations (including non-word inflections and missing closed-class terms): <https://wordnet.princeton.edu/frequently-asked-questions>.
- Fellbaum, Christiane, ed. (1998), *WordNet: An Electronic Lexical Database*, MIT Press. Princeton WordNet 3.0 copyright 2006 by Princeton University. License: <https://wordnet.princeton.edu/license-and-commercial-use>. The archive and its data/license are not redistributed in this repository; supply the official archive locally. Code only reads the hashed original archive in memory through Python's standard library; no network or file extraction in the evaluator.

WordNet relates contextual word senses, not arbitrary label strings. A shared synset supplies a lexical review cue, not proof that two proposition fields preserve the same referent, scope, role, tense, number, degree, or meaning in the source utterance. Even monosemy *in WordNet* is not proof of monosemy in language. Missing entries do not prove non-equivalence. A dictionary-attested possible base does not validate an inflected input or prove that the intended interpretation is that base. The archive is pinned and checksum-verified; there is no curated list of benchmark synonyms.

## Automated review hierarchy

1. Reuse the prior canonical report unchanged, including known/unknown/ambiguous classification, observed false-known denominator, missing predictions, literal and representation-only score. A malformed prediction never becomes a lexical match. Exact representational equality is not a new semantic score.
2. If a known/known pair has a structural diagnostic (fragment/property candidate; property/value boundary shift; truncation; bleed; reorder; unresolved entity; polarity requiring review), or an increased number of question marks or bounded request-start cues, route to structural/scope review before any lexical evidence. Extra question or request markers are candidates, not definitive errors: literal titles and quotations exist. The detection is intentionally incomplete, not a syntax parser.
3. For remaining different fields, compare `property` and `value` independently. Use the preceding sidecar's property presentation rules; preserve value case, numbers, punctuation and internal spacing. Whole-label exact lookup is limited to lowercase ASCII words separated by spaces, with WordNet's underscores used only internally as the lexical key. No lowercasing of values; no tokenwise substitutions, partial matches, fuzzy similarity, embeddings, derivational acceptance, antonym handling, transitive relations or broader/narrower WordNet paths.
4. Separate `morphology_review` (shared possible dictionary root in the same part of speech, from official exception data or single-token Morphy detachment rules), `unique_whole_label_synset_review` (each exact label has one indexed sense and both are the same sense), `ambiguous_whole_label_synset_review` (a shared exact sense exists but either has additional indexed senses), `no_shared_whole_label_evidence` (not proof of inequality), and `outside_lexical_scope` (abstain). If both a root and a synset cue exist, prioritize morphology and retain evidence for both. Preserve sense counts and IDs and shared dictionary roots, not gloss-derived verdicts.
5. Every item receives `semantic_equivalence: null`, and the aggregate remains `score: null`, `blocked_on_independent_contextual_adjudication`. No lexical cue changes the accepted match counts or contributes to an equivalence numerator.

## Independent human decision rubric for later conformance measurement

Freeze this decision protocol and the test challenge before annotation. A qualified adjudication must use the source utterance and explicit relation/schema interpretation (if available), accepted principal proposition and predicted proposition. Keep accepted gold and existing legacy/canonical scores fixed. Randomize/de-identify run identity, candidate/control role, order and prior scores; do not show the synonym-candidate category before annotators' initial decisions. At least two independent reviewers apply this rubric to each disputed known/known pair. Record each initial outcome, exact evidence span and concise field-specific rationale. A third reviewer may independently resolve disagreements; retain all original decisions and resolution. Do not label reviewers independent if one copied the other's output or had run identity/aggregate score disclosed.

Decision precedence:

1. **Malformed boundary / non-proposition:** the property is a dangling function word or quantity rather than the intended relation, entity roles are confused, or source content shifted between fields. An otherwise matching label cannot rescue an incorrect field boundary.
2. **Value truncation / bleed / embedded request:** information needed to identify the complete asserted value is omitted, extraneous factual detail is added, or another utterance/question/request is consumed. Judge against the source and the accepted proposition, not regex flags alone. Preserve quotation titles and literal question strings if the source warrants them.
3. **Semantic contradiction / material distinction:** different entity/referent, relation/frame/argument roles, polarity/scope/modality, temporal or numerical constraint, factual content, specific versus generic category, cardinality, comparison or tense. One-way entailment or mere thematic association is insufficient.
4. **Harmless morphology:** only where evidence establishes that the variation leaves the relation and complete asserted value unchanged. Schema names may have harmless inflection independent of the counts in the value. Do not presume plural/singular equivalence or tense/degree invariance for values.
5. **Contextual synonym equivalence:** both labels can substitute for the same salient sense *in both directions* in the proposition's exact source context, without losing or adding any material fact or changing syntax/roles, entity, polarity, time, number or scope. Full phrases may qualify; lexical match alone is not decisive. Record evidence for each changed field. Do not accept by similarity, first dictionary sense, lexical relation out of context, or a benchmark-specific synonym list.
6. **Unresolved:** if relevant context, schema sense, source span or reviewer consensus is insufficient, record abstention. An exact or representation-equivalent accepted match remains in the preceding diagnostic, not evidence that this new contextual process has occurred.

For future evaluation, pre-register the denominator and missing-data handling: use the same observed predicted-known denominator (including false-known as nonmatches) as the existing sidecar, report known/known and full coverage separately; show resolved equivalent, resolved non-equivalent by reason, unresolved, missing predictions, reviewer agreement and all paired counts. If any observed predicted-known item remains unadjudicated, report only a lower/upper bound with transparent unresolved count, not a point estimate. Independent source-context review and validity of the paired comparison are unmet prerequisites here. This rubric does not authorize changing runtime, accepted gold, production acceptance, or previous scorer output.

## Verification and frozen synthetic test

Python 3.12 (verified with 3.12.16); no additional Python dependencies. To reproduce locally with the externally obtained archive:

```sh
sha256sum /path/to/WordNet-3.0.tar.gz
WORDNET_3_0_ARCHIVE=/path/to/WordNet-3.0.tar.gz \
  python3.12 -m unittest -v reference.tests.test_proposition_semantics_lexical_review
```

The archive-pinned tests are explicitly skipped if the archive path is absent; the independent standard-library structural and fail-closed tests run without it. The synthetic corpus contains 16 whole-label cases and 15 proposition-pair cases. Both directions of each lexical pair are tested; gates, false-known/missing predictions, unchanged sidecar report, and absent semantic scores are also checked. The test includes positively and negatively qualified synthetic cases with similar morphological cues, ambiguity, malformed boundaries, value bleed/truncation, and embedded requests. Synthetic truth examples are not exported as a benchmark synonym inventory.

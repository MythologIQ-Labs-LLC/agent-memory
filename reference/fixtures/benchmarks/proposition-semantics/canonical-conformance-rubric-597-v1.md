# #597 conservative canonical conformance, v1

This sidecar is deliberately distinct from the accepted #594 evaluator and
its prior exact-label metric. It uses a narrower representation-preserving
rubric, not a new gold set or a claim that lexical synonyms are equivalent.
No runtime, observed benchmark errors, or gold-specific property labels
are needed to state these rules. No semantic property or value alias is admitted.

## Measurement contract

1. Only gold-known / predicted-known records with complete nonempty string
   principal entity, property and value may match. Literal matches require
   all three raw strings to be identical. False-known predictions remain
   in the predicted-known denominator; missing predictions are reported
   separately and not silently imputed.
2. Canonical representation matches permit Unicode NFC composition and
   trimming exterior whitespace in each component. Property labels in
   the explicit plain ASCII lexical grammar may normalize case and
   underscore/space/tab separators, consistent with lowercase lexical
   properties in the accepted annotation rubric. Existing standalone
   first-person entity labels I/me/myself/user/speaker/the user normalize to user;
   possessive labels and named entities are not rewritten.
3. Values retain internal whitespace, punctuation, case, order, repetition,
   negation, quantity, units, and spelling. Token containment, reordering,
   numeric conversion, stemming, synonym replacement, or substring matching
   never establishes equivalence. Property words are not stemmed.
4. Non-affirmed gold polarity triggers separate review; a triple match alone
   proves no polarity, aspect, cardinality, or temporal equivalence.
5. Diagnostic flags (non-exclusive) distinguish apparent singleton
   function-word/number properties, mechanically related morphology,
   consumed value prefixes, proper contiguous value segments (truncation
   or bleed), request-like suffix bleed and reorderings from unresolved
   entity/property/value differences. They are review candidates, not
   adjudicated errors or additional correct predictions. A complete
   matching value is never truncated just because its wording sounds
   request-like. Arbitrary property synonyms remain unresolved rather
   than malformed by default.

Literal and representation-only precision among observed predicted-known
records, and corresponding match rates among known-known pairs, are
reported separately. Part R remains a population sample and Part S is
reported per stratum; pooled items are diagnostic only. No aggregate
score is defined. The semantic-equivalence conformance score is null
until independent, approved semantic equivalences and adjudication
criteria exist. A representation match neither proves semantic equivalence
nor resolves #597's wider acceptance gates. Do not reinterpret the
accepted #594 score or tune rules against its observed failures.

## Synthetic falsifiers

The synthetic tests fix the distinction before benchmark comparison:
first-person/format-only equivalence and Unicode canonical composition;
unapproved owns/possesses synonym and collect/collects morphology;
number/article as a property and value-prefix loss; value containment,
ordering, repetition, case, quantities, units, explicit negation, and
request-like tails. The same request-like words in a complete matching
value remain intact. Missing predictions, false known, invalid triples,
duplicate identities, partitioning, and determinism are independently
tested.

# #596 bounded discourse-recognition candidate

**Disposition: implementation candidate; issue remains open.** Base #597 evaluator source `af759795c69a09bba1604b4cc4c979050fc7b2ce`; independent controls preregistered in `4de3a3ef0b15f3585e15b916a40bff5cd7733396`; runtime change and pre-score review controls frozen at `22aa9163cc5da5040a3e69e691e2d46b463ce45b`. No changes to main, the accepted v6 register, or frozen v7.

The observed defect was a mismatch between the existing discourse-opening question detector and the clause parser. Explicit assertions after comma-delimited discourse fillers were discarded. This fallback reuses the existing discourse vocabulary and parser only when the complete write has one otherwise-unparsed piece, with an explicit entity and nonempty affirmed proposition; it declines modal, conditional, quoted, historical, negated, addressee and change language. Existing recognized clauses take their original path. The 1.2.0 interpreter tag remains the unaccepted #597 candidate tag on this branch; exact code revision is pinned, not a new published interpreter baseline. No change to retention, lifecycle application, authority, ranking, or recall admission.

- Before repair: fourteen failing positive subtests across three preregistered test methods; negative controls pass. After: four methods pass, seven synthetic assertion pairs, 23 no-promotion controls (including three additional explicit-negation review controls frozen before score).
- Exact pinned requirements and Python 3.12.16 used. All 236 neighboring tests repeated on parent and candidate: same 227 passes and nine pre-existing failure signatures, no added failures. The legacy inventory expectation from #597 remains red, as do pre-existing version/currentness tests. None were rewritten.
- Actual governed writes demonstrated recognized same-value relation, no proposal, unchanged existing current identity and identical expanded semantics after close/reopen. `replay_persistence.py` is the exact reproducer, `persistence-result.json` the result.
- Exact #594 full 268-item predictions and report are byte-identical to immediate parent, with immutable gold/aliases/sample. Part R known recall 25/54 = 0.462963; precision 25/32 = 0.781250; seven unknown-to-known promotions inherited; strict exact slot/value precision zero. No new improvement against immediate parent, nor a measured regression. Per-stratum Part S metrics appear separately in `qualification.json`. No universal aggregate score.
- This is not external retrieval evidence or formal acceptance. #596's requirement of materially improved frozen-gold known recall without material precision loss, plus retrieval and regression gates, still needs resolution. The synthetic improvement is independently meaningful but not enough to close.

## Reproduction

Use exact parent `4de3a3ef0b15f3585e15b916a40bff5cd7733396` and source `22aa9163cc5da5040a3e69e691e2d46b463ce45b` in clean checkouts, Python 3.12 and `reference/requirements.txt` pins. Test source and accepted fixtures are all committed.

```sh
PYTHONPATH=reference python -m unittest discover -s reference/tests -p test_596_discourse_recognition.py -v
PYTHONPATH=reference python reference/run_proposition_semantics_score.py --output-dir <independent-output-dir>
PYTHONPATH=reference python -m unittest discover -s reference/tests -p 'test_597*.py' -v
PYTHONPATH=reference python -m unittest discover -s reference/tests -p 'test_proposition*.py' -v
PYTHONPATH=reference python -m unittest discover -s reference/tests -p test_write_time_proposition_semantics.py -v
PYTHONPATH=reference python -m unittest discover -s reference/tests -p 'test_write_temporal_aspect*.py' -v
PYTHONPATH=reference python -m unittest discover -s reference/tests -p test_typed_propositions.py -v
PYTHONPATH=reference python -m unittest discover -s reference/tests -p 'test_temporal_query_intent*.py' -v
```

The score runner performs its own immediate deterministic replay. Compare both emitted JSON files byte-for-byte and against the hashes in `qualification.json`. Natural-data prediction values are not redundantly republished here. Run the colocated evidence script from the candidate checkout via `PYTHONPATH=reference python /path/to/replay_persistence.py` and compare to the recorded result.

import hashlib
import json
import unittest
from pathlib import Path

import evaluate_rag_chunking_850 as C


class RagChunking850Tests(unittest.TestCase):
    def test_frozen_profile_bytes_and_unique_gold(self):
        raw = (Path(C.__file__).parent / "fixtures/850-chunking/profile-v1.json").read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), C.PROFILE_SHA)
        p = json.loads(raw)
        docs = {d["id"]: d["markdown"] for d in p["documents"]}
        self.assertEqual(len(docs), 8)
        self.assertEqual(len(p["queries"]), 18)
        for q in p["queries"]:
            self.assertTrue(C.gold_groups(docs, q["required_evidence_groups"]))

    def test_fixed_overlap_covers_all_words_and_respects_budget(self):
        text = " ".join(f"word{i}" for i in range(113))
        chunks = C.chunk_document("d", text, "fixed_overlap")
        self.assertEqual([x.words for x in chunks], [50, 50, 37])
        self.assertEqual(set().union(*(set(x.rendered.split()) for x in chunks)), set(text.split()))

    def test_recursive_and_lexical_cohesion_are_bounded_and_preserve_words(self):
        text = " ".join(f"word{i}" for i in range(111)) + ".\n\nFresh sentence. Final unrelated sentence."
        for strategy in ("recursive", "lexical_cohesion"):
            with self.subTest(strategy=strategy):
                chunks = C.chunk_document("d", text, strategy)
                self.assertTrue(all(c.words <= C.MAX_CHUNK for c in chunks))
                self.assertEqual(set().union(*(set(x.rendered.split()) for x in chunks)), set(text.split()))

    def test_heading_path_copied_and_replaced_at_sibling(self):
        text = "# Root\n## A\n### Child\nalpha one\n## B\nbeta two\n"
        chunks = C.chunk_document("d", text, "hierarchical_table_aware")
        a, b = chunks
        self.assertIn("# Root\n## A\n### Child", a.rendered)
        self.assertIn("# Root\n## B", b.rendered)
        self.assertNotIn("### Child", b.rendered)
        self.assertTrue(all(c.words <= C.MAX_CHUNK for c in chunks))

    def test_table_header_and_every_atomic_row_are_preserved(self):
        header = "| Thing | Storage | Quantity |"
        rows = [f"| item{i} | bay{i} | {i} boxes |" for i in range(10)]
        text = "# Inventory\n## Stock\n" + "\n".join([header, "| --- | --- | --- |", *rows])
        chunks = C.chunk_document("d", text, "hierarchical_table_aware")
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(header in c.rendered and c.words <= C.MAX_CHUNK for c in chunks))
        for row in rows:
            self.assertEqual(sum(row in c.rendered for c in chunks), 1)
        details = C.integrity({str(i): c for i, c in enumerate(chunks)}, {"d": text})
        self.assertEqual(details, {"complete_row_occurrences": 10, "complete_row_missing_header_occurrences": 0, "partial_row_occurrences": 0})

    def test_oversize_and_ragged_tables_fail_explicitly(self):
        for text in (
            "| A | B |\n| --- | --- |\n| " + " ".join(["word"] * 50) + " | x |",
            "| A | B |\n| --- | --- |\n| x |",
        ):
            with self.subTest(text=text[:20]), self.assertRaisesRegex(ValueError, "unsupported"):
                C.chunk_document("d", text, "hierarchical_table_aware")

    def test_source_identity_and_same_chunk_binding(self):
        docs = {"a":"header\nanswer", "b":"header\nanswer"}
        groups = C.gold_groups(docs,[{"document":"a","snippets":["header","answer"]}])
        chunks = {
            "header":C.Chunk("a",docs["a"],((0,6),)),
            "answer":C.Chunk("a",docs["a"],((7,13),)),
            "wrong_doc":C.Chunk("b",docs["b"],((0,13),)),
            "complete":C.Chunk("a",docs["a"],((0,13),)),
        }
        self.assertEqual(C.score_query(chunks,["header","answer","wrong_doc"],groups)["group_recall"],0)
        self.assertEqual(C.score_query(chunks,["complete"],groups)["group_recall"],1)

    def test_return_budget_and_zero_score(self):
        chunks = C.index_documents({f"d{i}":"needle "+("word "*48) for i in range(5)}, "fixed_overlap")
        returned = C.retrieve(chunks,"needle","fixed_overlap")
        self.assertEqual(len(returned),2)
        self.assertLessEqual(sum(chunks[i].words for i in returned), C.CONTEXT)
        self.assertEqual(C.retrieve(chunks,"absent","fixed_overlap"),[])

    def test_document_duplicate_context_cannot_inflate_group_recall(self):
        docs={"a":"fact"}
        chunk=C.Chunk("a","fact",((0,4),))
        groups=C.gold_groups(docs,[{"document":"a","snippets":["fact"]}])
        row=C.score_query({"one":chunk,"two":chunk},["one","two"],groups)
        self.assertEqual(row["covered_groups"],1)
        self.assertEqual(row["context_words"],2)


if __name__ == "__main__":
    unittest.main()

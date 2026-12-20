import unittest
import evaluate_learned_chunking_850 as E
import evaluate_rag_chunking_850 as C


class LearnedChunking850Tests(unittest.TestCase):
    def test_fixed_floor_strict_inequality(self):
        text = "unitA. unitB. unitC."
        spans = E.source_units(text)
        chunks, counts = E.segment("d", text, spans, [(1., 0.), (.3, 0.), (0., 1.)])
        self.assertEqual(len(chunks), 2)
        self.assertEqual(chunks[0].rendered, "unitA.\nunitB.")
        self.assertEqual(counts["semantic_boundaries"], 1)

    def test_high_similarity_still_respects_budget(self):
        text = " ".join(["word"] * 80)
        spans = E.source_units(text)
        chunks, counts = E.segment("d", text, spans, [(1., 0.)] * len(spans))
        self.assertEqual([c.words for c in chunks], [50, 30])
        self.assertEqual(counts["budget_boundaries"], 1)
        self.assertEqual(counts["semantic_boundaries"], 0)

    def test_vector_shape_and_nonfinite_refusal(self):
        for a, b in [((1.,), (1., 2.)), ((float("nan"),), (1.,))]:
            with self.assertRaises(ValueError):
                E.normalized_dot(a, b)

    def test_embedding_count_matches_source_units(self):
        with self.assertRaises(ValueError):
            E.segment("d", "one. two.", [(0,4), (5,9)], [(1.,)])

    def test_indexed_body_ranker_parity(self):
        chunks = C.index_documents({"a":"needle evidence", "b":"decoy evidence", "c":"needle"}, "fixed_overlap")
        texts = {i:c.rendered for i,c in chunks.items()}
        sizes = {i:c.words for i,c in chunks.items()}
        self.assertEqual(E.retrieve_indexed(texts,sizes,"needle"), C.retrieve(chunks,"needle","fixed_overlap"))


if __name__ == "__main__":
    unittest.main()

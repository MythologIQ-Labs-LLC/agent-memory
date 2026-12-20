import unittest
import numpy as np

from benchmark import dataset, load_profile, normalize, overlap_counts, validate_results, digest_matrix


class AnnProfileTests(unittest.TestCase):
    def test_deterministic_distinct_queries(self):
        p = dict(load_profile(), documents=100, queries=8)
        d, q = dataset(p)
        d2, q2 = dataset(p)
        np.testing.assert_array_equal(d, d2)
        np.testing.assert_array_equal(q, q2)
        np.testing.assert_allclose(np.linalg.norm(d,axis=1), np.ones(len(d)), atol=1e-6)
        np.testing.assert_allclose(np.linalg.norm(q,axis=1), np.ones(len(q)), atol=1e-6)
        self.assertFalse(np.any(np.all(d[:8] == q, axis=1)))
        self.assertEqual(digest_matrix(d), digest_matrix(d2))

    def test_overlap_at_ordered_prefix(self):
        exact = np.array([[0,1,2],[3,4,5]])
        cand = np.array([[1,0,2],[3,6,7]])
        self.assertEqual(overlap_counts(exact,cand,[1,2,3],8),
                         {'1':[0,1],'2':[2,1],'3':[3,1]})

    def test_invalid_result_rows(self):
        for ranks in (np.array([[1,1]]),np.array([[-1,1]]),
                      np.array([[1,4]]),np.array([[0.,1.]]),
                      np.array([[1,2,3]])):
            with self.assertRaises(ValueError):
                validate_results(ranks,4,2)

    def test_distinct_shape_refuses(self):
        with self.assertRaises(ValueError):
            overlap_counts(np.array([[1,2],[2,3]]), np.array([[1,2]]), [2], 4)

    def test_invalid_norm_refuses(self):
        for x in (np.array([[0.,0.]]),np.array([[float('nan'),1.]])):
            with self.assertRaises(ValueError):
                normalize(x)


if __name__ == '__main__':
    unittest.main()

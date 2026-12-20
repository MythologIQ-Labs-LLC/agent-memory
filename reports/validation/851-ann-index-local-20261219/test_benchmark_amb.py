import unittest
import numpy as np

from benchmark_amb import search_plan,pair,create_indices,profile


class PhysicalAmbTests(unittest.TestCase):
    def test_search_plan(self):
        partition={'user-a':np.zeros((3,384))}
        self.assertEqual(search_plan(('q','user-a',' ',1),partition),('blank_query',0))
        self.assertEqual(search_plan(('q','user-a','a',0),partition),('zero_budget',0))
        self.assertEqual(search_plan(('q','user-b','a',20),partition),('no_eligible_corpus',0))
        self.assertEqual(search_plan(('q','user-a','a',20),partition),('searched',3))
        self.assertEqual(search_plan(('q','user-a','a',1),partition),('searched',1))

    def test_pair_exact_set_but_order_differs(self):
        row=dict(query_id='q',status='searched',requested_k=2,effective_k=2)
        result=pair([dict(row,ranked_ids=['a','b'])],[dict(row,ranked_ids=['b','a'])])[0]
        self.assertEqual(result['overlap_recall'],1)
        self.assertFalse(result['exact_order_equal'])

    def test_empty_is_unscored(self):
        row=dict(query_id='q',status='zero_budget',requested_k=0,effective_k=0,ranked_ids=[])
        result=pair([row],[row])[0]
        self.assertIsNone(result['overlap_recall'])

    def test_ambiguous_pair_refuses(self):
        row=dict(query_id='q',status='searched',requested_k=2,effective_k=2,ranked_ids=['a','b'])
        for other in (dict(row,query_id='q2'),dict(row,ranked_ids=['a','a'])):
            with self.assertRaises(ValueError):
                pair([row],[other])

    def test_small_partitions_and_no_forced_ivf(self):
        data={'a':np.zeros((2,384),dtype=np.float32),'b':np.zeros((1,384),dtype=np.float32)}
        for kind in ('flat','hnsw'):
            indices=create_indices(kind,profile(),data)
            self.assertEqual({k:i.ntotal for k,i in indices.items()},{'a':2,'b':1})
        with self.assertRaises(ValueError):
            create_indices('ivf',profile(),data)


if __name__=='__main__':
    unittest.main()

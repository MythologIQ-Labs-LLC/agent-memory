import unittest
from measure_memory import parse_rollup

class TestRollup(unittest.TestCase):
    raw='Rss: 15 kB\nPss: 12 kB\nPrivate_Clean: 1 kB\nPrivate_Dirty: 7 kB\nIgnored: 10 kB\n'

    def test_parse(self):
        self.assertEqual(parse_rollup(self.raw),dict(Rss=15,Pss=12,Private_Clean=1,Private_Dirty=7))

    def test_incomplete_and_units_fail(self):
        for raw in (self.raw.replace('Pss: 12 kB',''),self.raw.replace('15 kB','15 MB'),
                    self.raw.replace('15 kB','-1 kB'),self.raw+'Rss: 13 kB\n'):
            with self.assertRaises(ValueError):
                parse_rollup(raw)

if __name__=='__main__':
    unittest.main()

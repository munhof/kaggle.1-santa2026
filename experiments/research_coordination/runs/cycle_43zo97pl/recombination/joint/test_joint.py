import unittest

from joint import union_rules, compare_lengths


class JointTests(unittest.TestCase):
    def test_union_retains_historical_and_fresh_producers(self):
        old = {6: (('+',3,3),), 4: (('+',2,2),)}
        new = {6: (('*',2,3),), 9: (('*',3,3),)}
        merged = union_rules(old,new)
        self.assertEqual(set(merged[6]),{('+',3,3),('*',2,3)})
        self.assertEqual(merged[4],old[4])
        self.assertEqual(merged[9],new[9])

    def test_margins_respect_best_program_per_puzzle(self):
        self.assertEqual(compare_lengths(30,27,25,24),
                         {'saved':6,'over_prior':3,'over_standalone':1,'over_best':1})

    def test_tie_against_already_combined_control(self):
        self.assertEqual(compare_lengths(30,20,21,20)['over_best'],0)

import unittest

from elf_calculator.constructors.elf_baselines import Puzzle
from selective_m2 import candidates_for


class SelectiveM2Tests(unittest.TestCase):
    def setUp(self):
        self.puzzle = Puzzle("fixture", [2, 3], [15, 17], 30)
        self.original = [
            ["+", 0, 1, 2], ["+", 2, 2, 3], ["+", 3, 2, 4], ["+", 4, 0, 5],
        ]
        self.first = [[5, "+", 2, 3], [15, "*", 5, 3], [17, "+", 15, 2]]
        self.second = [[5, "+", 2, 3], [10, "*", 2, 5], [15, "+", 10, 5], [17, "+", 15, 2]]

    def row(self, dag, method="G9"):
        return dict(id="fixture", puzzle_id="fixture", baseline=4, method=method,
                    attempts=[dict(status="SAT", evaluation={"graph": dag, "validation_status": "valid"})])

    def test_incomparable_novel_rules_make_pair_eligible(self):
        options, report = candidates_for(
            self.puzzle, self.original, [self.row(self.first), self.row(self.second)])
        self.assertEqual(len(options), 2)
        self.assertEqual(report["eligible_pairs"], 1)

    def test_topological_and_commutative_canonicalization_ignores_duplicates(self):
        flipped = [[v, op, b, a] for v, op, a, b in self.first]
        options, report = candidates_for(
            self.puzzle, self.original, [self.row(self.first), self.row(flipped)])
        self.assertEqual(len(options), 1)
        self.assertEqual(report["eligible_pairs"], 0)

    def test_bad_arithmetic_and_non_g9_outcomes_excluded(self):
        forged = self.first[:-1] + [[17, "/", 15, 2]]
        options, report = candidates_for(self.puzzle, self.original, [
            self.row(self.first), self.row(self.second, method="G8-regional"), self.row(forged),
        ])
        self.assertEqual(len(options), 1)
        self.assertEqual(report["eligible_pairs"], 0)
        self.assertEqual(len(report["invalid"]), 1)

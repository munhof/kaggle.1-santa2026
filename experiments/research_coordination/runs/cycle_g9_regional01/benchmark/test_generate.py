import unittest

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_partial import ordered, recipes
from generate import additive_chain, certify, compile_graph, intact_live, partition


class BenchmarkTests(unittest.TestCase):
    def test_known_optimum_with_two_outputs(self):
        puzzle = Puzzle("demo", [2], [4, 6], 16)
        witness, certificate = certify(puzzle, 5)
        self.assertEqual(validate(puzzle, witness)["steps"], 2)
        self.assertEqual(certificate["lower_bound"], 2)
        self.assertTrue(certificate["proven"])

    def test_connected_degradation_improves_and_has_no_dead_steps(self):
        puzzle = Puzzle("demo", [3, 6], [18], 40)
        # 6 is initially available, so the chain must reuse it without emitting it.
        graph = {18: ("*", 3, 6)}
        expanded = additive_chain(puzzle, graph, 18, 3, 6)
        code = compile_graph(puzzle, graph | expanded)
        self.assertEqual(validate(puzzle, code)["steps"], 4)
        self.assertEqual(len(intact_live(puzzle, code)), len(code))
        self.assertEqual(len(ordered(puzzle.starting_values, puzzle.targets, recipes(puzzle, code))), 4)

    def test_emitted_overwrite_unused_by_goal_is_dead(self):
        p = Puzzle("demo", [2], [4], 16)
        code = [["+", 0, 0, 1], ["+", 0, 1, 1]]
        validate(p, code)
        self.assertEqual(intact_live(p, code), {0})

    def test_split_balanced_is_deterministic(self):
        values = ["e", "a", "c", "f", "b", "d"]
        mapping = partition(values, 42)
        self.assertEqual(mapping, partition(list(reversed(values)), 42))
        self.assertEqual(sorted(mapping.values()), sorted(["development", "calibration", "holdout"] * 2))


if __name__ == "__main__":
    unittest.main()

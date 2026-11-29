import unittest
from unittest.mock import patch

from elf_calculator.constructors.elf_baselines import Puzzle
from elf_calculator.optimizers.elf_partial import recipes
from scripts import experimental_recipe_transfer as exp
from scripts.recipe_reassessment import candidate_graph_hash, compile_candidate


class RecipeReassessmentTest(unittest.TestCase):
    def test_frozen_candidate_runs_all_schedulers_on_same_graph(self):
        puzzle = Puzzle('synthetic', [2, 3], [5], 20, 48)
        original = [['+', 0, 1, 2]]
        graph = {5: ('+', 2, 3)}
        seen = []

        def fake_plan(strategy, p, candidate_graph, base):
            seen.append((strategy, candidate_graph_hash(candidate_graph)))
            return original, {}

        with patch('scripts.recipe_reassessment.plan', side_effect=fake_plan):
            result = compile_candidate(puzzle, original, graph)

        self.assertEqual([x[0] for x in seen], ['S0', 'S1', 'S3'])
        self.assertEqual(len({x[1] for x in seen}), 1)
        self.assertEqual(result['selected'], original)
        self.assertEqual(result['winner'], 'original')

    def test_fallback_is_preserved_when_all_schedulers_fail(self):
        puzzle = Puzzle('synthetic', [2, 3], [5], 20, 48)
        original = [['+', 0, 1, 2]]
        with patch('scripts.recipe_reassessment.plan', side_effect=ValueError('compile')):
            result = compile_candidate(puzzle, original, {5: ('+', 2, 3)})
        self.assertEqual(result['selected'], original)
        self.assertEqual(result['winner'], 'original')
        self.assertEqual(set(result['errors']), {'S0', 'S1', 'S3'})

    def test_patch_evaluator_records_multistrategy_lengths(self):
        puzzle = Puzzle('synthetic', [2, 3], [5, 6], 20, 48)
        base = [['+', 0, 1, 2], ['*', 0, 1, 3], ['+', 0, 0, 4]]
        own = recipes(puzzle, base)
        compiled = [['+', 0, 1, 2], ['+', 1, 1, 3]]
        with patch('scripts.dag_scheduling_experiment.plan',
                   side_effect=lambda strategy, p, graph, original: (compiled, {})):
            code, result = exp._evaluate_patch(puzzle, base, {6: ('+', 3, 3)},
                                               set(puzzle.starting_values), own, 2,
                                               diagnostics=True, compiler_mode='C1')
        self.assertEqual(code, compiled)
        self.assertEqual(result['strategy_lengths'], {'S0': 2, 'S1': 2, 'S3': 2})

    def test_pilot_can_materialize_generated_patch_before_compilation(self):
        from scripts.recipe_transfer_pilot import run_arm
        puzzle = Puzzle('synthetic', [2, 3, 4], [6], 20, 48)
        base = [['*', 0, 1, 3], ['+', 2, 0, 4]]
        seen = []
        donor = [('donor', {6: ('+', 3, 3)})]
        run_arm(puzzle, base, 'E0', donor, [], 1, 0, lambda event: None,
                'test', candidate_sink=lambda *args: seen.append(args))
        self.assertTrue(seen)


if __name__ == '__main__':
    unittest.main()

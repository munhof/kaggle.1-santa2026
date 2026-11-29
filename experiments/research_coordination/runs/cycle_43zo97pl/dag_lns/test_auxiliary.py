import json
from pathlib import Path
import subprocess
import unittest

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.dag_lns_driver import DagLnsConfig, _serialize_input
from elf_calculator.optimizers.elf_schedule_select import select_schedule


class SharedAuxiliaryRepair(unittest.TestCase):
    @staticmethod
    def neighborhood(puzzle, graph):
        config = DagLnsConfig(seconds=1.0, enable_d1=False, enable_d2=False, enable_d3=False)
        payload = 'ENABLE_D4 1\n' + _serialize_input(puzzle, graph, config)
        binary = Path(__file__).with_name('dag_lns').resolve()
        process = subprocess.run([binary], input=payload, text=True, capture_output=True, check=True)
        return [json.loads(line) for line in process.stdout.splitlines()]

    def test_repair_shortens_shared_cone_and_preserves_both_consumers(self):
        puzzle = Puzzle('shared', [2, 3, 5], [16, 14], 100)
        original = [['+', 0, 0, 3], ['+', 3, 0, 4], ['+', 4, 2, 5],
                    ['+', 5, 2, 6], ['+', 5, 1, 7]]
        graph = {4: ('+', 2, 2), 6: ('+', 4, 2), 11: ('+', 6, 5),
                 16: ('+', 11, 5), 14: ('+', 11, 3)}
        messages = self.neighborhood(puzzle, graph)
        found = [msg for msg in messages if msg['type'] == 'candidate']
        self.assertTrue(found)
        self.assertEqual(found[0]['destroy'], 'D4')
        result = {v: (op, a, b) for v, op, a, b in found[0]['recipes']}
        self.assertEqual(result[16], graph[16])
        self.assertEqual(result[14], graph[14])
        compiled, _ = select_schedule(puzzle, original, result)
        self.assertEqual(validate(puzzle, compiled)['steps'], 4)
        self.assertGreater(messages[-1]['d4_tries'], 0)


    def test_descendant_is_not_a_repair_anchor(self):
        puzzle = Puzzle('no_cycle', [2], [14, 24], 100)
        graph = {4: ('+', 2, 2), 6: ('+', 4, 2), 12: ('*', 6, 2),
                 14: ('+', 12, 2), 24: ('*', 12, 2)}
        messages = self.neighborhood(puzzle, graph)
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]['d4_tries'], 1)
        self.assertEqual(messages[0]['invalid_cycle'], 0)


if __name__ == '__main__':
    unittest.main()

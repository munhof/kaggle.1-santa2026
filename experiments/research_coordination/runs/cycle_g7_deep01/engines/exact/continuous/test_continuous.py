import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from elf_calculator.constructors.elf_baselines import Puzzle
from run_control import PID, check_bank, checked_input, evaluate, fresh_output


class ContinuousControlTests(unittest.TestCase):
    def test_frozen_program_and_cutoff(self):
        puzzle, program, snapshot, row = checked_input()
        self.assertEqual(puzzle.id, PID)
        self.assertEqual(len(program), 77)
        self.assertEqual(row["engine_metrics"]["cutoff"], 76)
        self.assertTrue(snapshot["state"]["bank_hash"])

    def test_rejects_drifted_producer_bank(self):
        original = {3: [("+", 1, 2)]}
        from run_control import digest
        snap = {"state": {"bank_hash": digest(["archive", original])}}
        check_bank(original, "archive", snap)
        with self.assertRaisesRegex(ValueError, "bank"):
            check_bank({3: [("*", 1, 3)]}, "archive", snap)

    def test_timeout_is_one_unsplit_call_without_certificate(self):
        p = Puzzle(PID, [2, 3], [5], 50)
        program = [["+", 0, 1, 2]]
        pool = {5: [("+", 2, 3)]}
        from run_control import digest
        snap = {"state": {"bank_hash": digest(["archive", pool])}}
        with patch("run_control.input_pool", return_value=(pool, "archive")), patch(
            "run_control.contract_pool", return_value=pool
        ) as contract, patch("run_control.solve", return_value=(None, {"milp_status": "TIME_LIMIT"})) as solver:
            result = evaluate(p, program, snap, 1)
        contract.assert_called_once_with(p, pool, [])
        self.assertEqual(solver.call_count, 1)
        self.assertEqual(result["solver"]["milp_status"], "TIME_LIMIT")
        self.assertFalse(result["witness"])
        self.assertEqual(result["cutoff"], 0)
        json.dumps(result)

    def test_existing_output_is_preserved(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "metrics.json"
            path.write_text("previous")
            with self.assertRaises(FileExistsError):
                fresh_output(path, {"result": "new"})
            self.assertEqual(path.read_text(), "previous")

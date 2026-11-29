import json
from pathlib import Path
import tempfile
import unittest

from frozen_multistart import checked_ids, collect_improvements, parse_for_arm, checked_arm


class FrozenMultistartTests(unittest.TestCase):
    def test_exact_order_and_unique_frozen_ids(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            path = Path(tmp) / "ids.json"
            dataset = {"ids": ["p1", "p2"], "ids_file": str(path)}
            path.write_text(json.dumps({"selected_ids": dataset["ids"]}))
            self.assertEqual(checked_ids(dataset), ["p1", "p2"])
            for ids in (["p2", "p1"], ["p1", "p1"], ["p1"], ["p1", "p2", "p3"]):
                path.write_text(json.dumps({"selected_ids": ids}))
                with self.assertRaises(ValueError):
                    checked_ids(dataset)

    def test_gates_off_subset_and_retains_strict_improvements(self):
        baseline = {"p1": [1, 2], "p2": [1], "p3": [3]}
        self.assertEqual(
            collect_improvements(baseline, ["p1", "p2"], [
                {"p1": [4], "p2": [1], "p3": [3]},
                {"p1": [5], "p2": [1], "p3": [3]},
            ]),
            {"p1": [4]},
        )
        for portfolio in ({"p1": [4], "p2": [1], "p3": [4]},
                          {"p1": [1, 2], "p2": [1, 2], "p3": [3]},
                          {"p1": [1, 2], "p2": [1]}):
            with self.assertRaises(ValueError):
                collect_improvements(baseline, ["p1", "p2"], [portfolio])

    def test_control_and_treatment_have_equal_total_budget(self):
        dataset = {"ids_file": "frozen.json", "puzzles": "puzzles.csv", "baseline": "base.csv"}
        control = parse_for_arm(dataset, "M0", 1.0, 42, Path("control"))
        treatment = parse_for_arm(dataset, "M3", 1.0, 42, Path("treatment"))
        self.assertEqual(control.seconds, treatment.seconds)
        self.assertEqual(control.subset_file, treatment.subset_file)
        self.assertEqual((control.workers, treatment.workers), (1, 1))
        self.assertTrue(treatment.allow_scored_experiment)


    def test_arm_match_checks_protocol_and_frozen_input_hashes(self):
        dataset = {"puzzles": "data.csv", "baseline": "base.csv",
                   "sha256": {"data.csv": "datahash", "base.csv": "basehash"},
                   "ids": ["p1"]}
        manifest = {"target_ids": ["p1"], "puzzles_sha256": "datahash",
                    "baseline_sha256": "basehash", "arm": "M0", "workers": 1,
                    "worker_kwargs": {"total_seconds": 1.0, "base_seed": 42}}
        self.assertTrue(checked_arm(dataset, manifest, "M0", 1.0, 42))
        for override in ({"target_ids": ["p2"]}, {"workers": 2}, {"arm": "M3"},
                         {"baseline_sha256": "old"}):
            self.assertFalse(checked_arm(dataset, manifest | override, "M0", 1.0, 42))
        self.assertFalse(checked_arm(dataset, manifest, "M0", 2.0, 42))

"""Regression tests for G7 Deep Arithmetic checkpoint binding and recovery integrity."""
from __future__ import annotations

import copy
import csv
import json
import sys
import unittest
from pathlib import Path

G7 = Path(__file__).resolve().parents[1]
ROOT = G7.parents[3]
sys.path[:0] = [str(ROOT), str(G7 / "validation")]

from elf_calculator.constructors.elf_baselines import Puzzle
from validate_g7 import audit_checkpoint, checkpoint_binding


class TestDeepCheckpointBindingRegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = json.loads((G7 / "manifest.json").read_text())
        cls.puzzles = {
            r["id"]: Puzzle.from_dict(r)
            for r in csv.DictReader(open(ROOT / cls.manifest["puzzles"]))
            if r["id"] in cls.manifest["ids"]
        }
        cls.baseline = {
            r["id"]: json.loads(r["program"])
            for r in csv.DictReader(open(ROOT / cls.manifest["baseline"]))
            if r["id"] in cls.manifest["ids"]
        }

    def test_all_12_final_deep_checkpoints_pass_strict_binding_and_audit(self):
        for pid in self.manifest["ids"]:
            ckpt_path = G7 / "checkpoints" / f"{pid}_deep.json"
            self.assertTrue(ckpt_path.exists(), f"Missing {ckpt_path}")
            record = json.loads(ckpt_path.read_text())
            expected_binding = checkpoint_binding(
                (pid, "deep"), self.baseline[pid], G7 / "manifest.json"
            )
            self.assertEqual(record["binding"], expected_binding)
            # Full independent audit must succeed without disabling binding checks
            audit_checkpoint(
                record,
                (pid, "deep"),
                self.puzzles[pid],
                self.baseline[pid],
                self.manifest["seed"],
                expected_binding,
            )

    def test_archived_original_deep_checkpoint_rejected_by_binding_check(self):
        # Verify that compatibility check is NOT disabled and rejects mismatched binding
        pid = "scored_0798"
        orig_path = G7 / "benchmarks/t1_deep_binding_replay" / f"{pid}_deep.original.json"
        self.assertTrue(orig_path.exists())
        record = json.loads(orig_path.read_text())
        expected_binding = checkpoint_binding(
            (pid, "deep"), self.baseline[pid], G7 / "manifest.json"
        )
        self.assertNotEqual(record["binding"], expected_binding)
        with self.assertRaises(ValueError):
            audit_checkpoint(
                record,
                (pid, "deep"),
                self.puzzles[pid],
                self.baseline[pid],
                self.manifest["seed"],
                expected_binding,
            )

    def test_tampered_binding_always_rejected(self):
        pid = "scored_0887"
        record = json.loads((G7 / "checkpoints" / f"{pid}_deep.json").read_text())
        tampered = copy.deepcopy(record)
        tampered["binding"] = "0" * 64
        expected_binding = checkpoint_binding(
            (pid, "deep"), self.baseline[pid], G7 / "manifest.json"
        )
        with self.assertRaises(ValueError):
            audit_checkpoint(
                tampered,
                (pid, "deep"),
                self.puzzles[pid],
                self.baseline[pid],
                self.manifest["seed"],
                expected_binding,
            )


if __name__ == "__main__":
    unittest.main()

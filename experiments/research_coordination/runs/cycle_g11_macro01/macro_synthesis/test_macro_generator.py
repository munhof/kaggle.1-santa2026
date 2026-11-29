"""Comprehensive unit tests for macro_generator.py across all 5 Santa 2026 families."""
from __future__ import annotations

import csv
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
THIS_DIR = Path(__file__).resolve().parent
if str(THIS_DIR) not in sys.path:
    sys.path.insert(0, str(THIS_DIR))

from elf_calculator.constructors.elf_baselines import Puzzle
from elf_calculator.optimizers.elf_partial import ordered
from scripts.experimental_recipe_transfer import checked
from scripts.global_regions import signature

from macro_generator import (
    base_decomp,
    mixed_decomp,
    mult_decomp,
    shared_hub_decomp,
    synthesize_macro,
    tiny_decomp,
    verify_producers,
)

REQUIRED_KEYS = {
    "puzzle_id",
    "method",
    "strategy",
    "family",
    "producers",
    "target_count",
    "shared_hubs",
    "global_dag_cost",
    "candidate_hash",
    "cpu_seconds",
    "provenance",
}


def load_practice_by_family(per_family: int = 2) -> dict[str, list[Puzzle]]:
    by_fam: dict[str, list[Puzzle]] = {}
    with open(ROOT / "practice_puzzles.csv", newline="") as f:
        for row in csv.DictReader(f):
            fam = row["family"]
            lst = by_fam.setdefault(fam, [])
            if len(lst) < per_family:
                lst.append(Puzzle.from_dict(row))
    return by_fam


def assert_valid_candidate(tc: unittest.TestCase, puzzle: Puzzle, cand: dict) -> None:
    tc.assertTrue(REQUIRED_KEYS <= set(cand.keys()), f"Missing keys: {REQUIRED_KEYS - set(cand.keys())}")
    tc.assertEqual(cand["puzzle_id"], puzzle.id)
    tc.assertEqual(cand["target_count"], len(puzzle.targets))
    tc.assertEqual(cand["global_dag_cost"], len(cand["producers"]))
    tc.assertGreaterEqual(cand["shared_hubs"], 0)
    tc.assertGreaterEqual(cand["cpu_seconds"], 0.0)
    tc.assertEqual(cand["candidate_hash"], signature(cand["producers"]))

    # Independent replay verification
    verify_producers(puzzle, cand["producers"])
    avail = set(puzzle.starting_values)
    graph = {}
    for v, op, a, b in cand["producers"]:
        tc.assertIn(a, avail)
        tc.assertIn(b, avail)
        tc.assertNotIn(v, avail)
        tc.assertEqual(checked(op, a, b, puzzle.value_limit), v)
        tc.assertGreaterEqual(v, 1)
        tc.assertLessEqual(v, puzzle.value_limit)
        avail.add(v)
        graph[v] = (op, a, b)
    tc.assertTrue(set(puzzle.targets) <= avail)

    # Confirm no dead producers remain
    live = ordered(set(puzzle.starting_values), puzzle.targets, graph)
    tc.assertIsNotNone(live)
    tc.assertEqual(len(live), len(cand["producers"]), "Dead producers were not pruned!")


class TestMacroGenerator(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.by_family = load_practice_by_family(per_family=2)
        assert set(cls.by_family.keys()) == {"independent", "shared", "multiplicative", "mixed", "tiny"}

    def test_all_five_families_family_aware(self) -> None:
        """Run family-aware synthesize_macro on 2 real practice puzzles per family."""
        for fam, puzzles in sorted(self.by_family.items()):
            for p in puzzles:
                with self.subTest(family=fam, puzzle_id=p.id):
                    cands = synthesize_macro(p, family=fam, confidence=0.95, budget_s=0.4)
                    self.assertGreater(len(cands), 0, f"No candidates for {fam}/{p.id}")
                    hashes = [c["candidate_hash"] for c in cands]
                    self.assertEqual(len(hashes), len(set(hashes)), "Duplicate candidate_hash")
                    # Check sorted by (global_dag_cost, -shared_hubs, candidate_hash)
                    keys = [(c["global_dag_cost"], -c["shared_hubs"], c["candidate_hash"]) for c in cands]
                    self.assertEqual(keys, sorted(keys))
                    for c in cands:
                        assert_valid_candidate(self, p, c)
                        self.assertEqual(c["family"], fam)
                        self.assertEqual(c["provenance"]["dispatch_mode"], "family_aware")

    def test_individual_strategies(self) -> None:
        """Directly test each of the 5 algebraic mechanisms on matching real puzzles."""
        p_ind = self.by_family["independent"][0]
        p_mul = self.by_family["multiplicative"][0]
        p_shr = self.by_family["shared"][0]
        p_mix = self.by_family["mixed"][0]
        p_tny = self.by_family["tiny"][0]

        for fn, p, fam in (
            (base_decomp, p_ind, "independent"),
            (mult_decomp, p_mul, "multiplicative"),
            (shared_hub_decomp, p_shr, "shared"),
            (mixed_decomp, p_mix, "mixed"),
            (tiny_decomp, p_tny, "tiny"),
        ):
            with self.subTest(strategy=fn.__name__, puzzle_id=p.id):
                cands = fn(p, family=fam, budget_s=0.3)
                self.assertGreater(len(cands), 0)
                for c in cands:
                    assert_valid_candidate(self, p, c)

    def test_uncertain_and_auto_and_blind_dispatch(self) -> None:
        """Verify uncertain (confidence < 0.70), auto, and strategies=['all'] dispatch."""
        p = self.by_family["shared"][1]  # practice_0006 (medium)

        # Uncertain dispatch with family_probs
        cands_unc = synthesize_macro(
            p,
            family="shared",
            family_probs={"shared": 0.45, "mixed": 0.35, "multiplicative": 0.20},
            confidence=0.45,
            budget_s=0.4,
        )
        self.assertGreater(len(cands_unc), 0)
        strats_unc = {c["strategy"].split(":")[0] for c in cands_unc}
        self.assertGreaterEqual(len(strats_unc), 3, f"Expected portfolio across >=3 mechanisms, got {strats_unc}")
        for c in cands_unc:
            assert_valid_candidate(self, p, c)
            self.assertEqual(c["provenance"]["dispatch_mode"], "uncertain_portfolio")

        # Auto dispatch
        cands_auto = synthesize_macro(p, family="auto", confidence=1.0, budget_s=0.4)
        self.assertGreater(len(cands_auto), 0)
        for c in cands_auto:
            assert_valid_candidate(self, p, c)
            self.assertEqual(c["provenance"]["dispatch_mode"], "auto_portfolio")

        # Family-blind ablation mode
        cands_all = synthesize_macro(p, family="shared", strategies=["all"], budget_s=0.4)
        self.assertGreater(len(cands_all), 0)
        strats_all = {c["strategy"].split(":")[0] for c in cands_all}
        self.assertGreaterEqual(len(strats_all), 3)
        for c in cands_all:
            assert_valid_candidate(self, p, c)
            self.assertEqual(c["provenance"]["dispatch_mode"], "family_blind_all")

    def test_edge_cases(self) -> None:
        """Targets already in starting_values and targets equal to value_limit."""
        # 1. All targets already in starting_values
        p_trivial = Puzzle(id="edge_trivial", starting_values=[3, 7, 11], targets=[3, 11], value_limit=20)
        cands = synthesize_macro(p_trivial, family="tiny", budget_s=0.1)
        self.assertGreater(len(cands), 0)
        self.assertEqual(cands[0]["global_dag_cost"], 0)
        assert_valid_candidate(self, p_trivial, cands[0])

        # 2. Target right at value_limit (tests signed-digit overflow guard)
        p_tight = Puzzle(
            id="edge_tight",
            starting_values=[5, 13],
            targets=[1023, 1024, 2047],
            value_limit=2047,
        )
        cands_tight = synthesize_macro(p_tight, family="auto", budget_s=0.3)
        self.assertGreater(len(cands_tight), 0)
        for c in cands_tight:
            assert_valid_candidate(self, p_tight, c)

    def test_tiny_exact_bfs_compactness(self) -> None:
        """Verify tiny_decomp finds a very compact exact DAG on real tiny puzzles."""
        for p in self.by_family["tiny"]:
            cands = tiny_decomp(p, family="tiny", budget_s=0.3)
            self.assertGreater(len(cands), 0)
            best = min(cands, key=lambda c: c["global_dag_cost"])
            assert_valid_candidate(self, p, best)
            # For tiny puzzles with <=4 targets and value_limit<=20, exact BFS should be very small
            self.assertLessEqual(best["global_dag_cost"], len(p.targets) + 4)


if __name__ == "__main__":
    unittest.main(verbosity=2)

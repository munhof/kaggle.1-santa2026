"""Unit and P0 regression tests for G10 Internal Scaffold Miner (Agent A1)."""
from __future__ import annotations

import csv
import json
from pathlib import Path
import sys
import tempfile
import unittest

MINER_DIR = Path(__file__).resolve().parent
REPO_ROOT = MINER_DIR.parents[4]
for p in (str(MINER_DIR), str(REPO_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from elf_calculator.constructors.elf_baselines import Puzzle
from scaffold_miner import (
    _ancestors,
    _consumers,
    _is_convex,
    _live_graph,
    compute_slack,
    mine_cohort,
    mine_internal_scaffolds,
)

PRACTICE_PUZZLES_CSV = REPO_ROOT / "practice_puzzles.csv"
PRE_G9_PRACTICE_CSV = REPO_ROOT / "experiments/research_coordination/runs/cycle_g8_exact01/portfolios/practice.csv"

REQUIRED_CONTRACT_FIELDS = {
    "puzzle_id",
    "contract_id",
    "region_id",
    "nodes",
    "inputs",
    "outputs",
    "external_consumers",
    "region_size",
    "input_count",
    "output_count",
    "target_count",
    "slack",
    "shared_outputs",
    "private_producers",
    "expansion_depth",
    "source_generator",
    "surviving_dependencies_count",
}


def _load_puzzle_and_program(puzzle_id: str) -> tuple[Puzzle, list[str]]:
    puzzle = None
    with PRACTICE_PUZZLES_CSV.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            if row["id"] == puzzle_id:
                puzzle = Puzzle.from_dict(row)
                break
    if puzzle is None:
        raise AssertionError(f"missing puzzle {puzzle_id}")

    program = None
    with PRE_G9_PRACTICE_CSV.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            if row["id"] == puzzle_id:
                program = json.loads(row["program"])
                break
    if program is None:
        raise AssertionError(f"missing program for {puzzle_id}")
    return puzzle, program


class TestScaffoldMiner(unittest.TestCase):
    def test_slack_definition_exact(self) -> None:
        self.assertEqual(compute_slack(5, 4), 0)
        self.assertEqual(compute_slack(10, 8), 1)
        self.assertEqual(compute_slack(12, 8), 3)
        self.assertEqual(compute_slack(5, 5), -1)

    def test_convexity_rejection_and_no_cyclic_boundary(self) -> None:
        # Build a synthetic DAG with a diamond where excluding the middle node
        # creates a non-convex region:
        # seed: 2 (reg 0)
        # r1 = 2 + 2 = 4
        # r2 = 4 + 2 = 6
        # r3 = 6 + 2 = 8
        # r4 = 4 + 8 = 12   (depends on 4 and 8; 8 depends on 6 which depends on 4)
        # r5 = 12 + 2 = 14  (target)
        puzzle = Puzzle(id="syn_convex", starting_values=[2], targets=[14], value_limit=1000)
        program = [
            ["+", 0, 0, 1],  # 4
            ["+", 1, 0, 2],  # 6
            ["+", 2, 0, 3],  # 8
            ["+", 1, 3, 4],  # 12
            ["+", 4, 0, 5],  # 14 (target)
        ]
        graph = _live_graph(puzzle, program)
        ancestors = _ancestors(graph)

        # Region {4, 12} has inputs {2, 8}; 8 has ancestor 4 in {4, 12} -> NON-CONVEX
        non_convex_nodes = {4, 12}
        inputs = {op for v in non_convex_nodes for op in graph[v][1:] if op not in non_convex_nodes}
        self.assertIn(8, inputs)
        self.assertFalse(_is_convex(non_convex_nodes, inputs, ancestors))

        # Now mine on a larger synthetic puzzle and verify EVERY emitted contract is convex
        puzzle2 = Puzzle(id="syn_diamond", starting_values=[2], targets=[26], value_limit=1000)
        program2 = [
            ["+", 0, 0, 1],  # 4
            ["+", 1, 0, 2],  # 6
            ["+", 2, 0, 3],  # 8
            ["+", 3, 0, 4],  # 10
            ["+", 1, 4, 5],  # 14 (uses 4 and 10)
            ["+", 5, 2, 6],  # 20 (uses 14 and 6)
            ["+", 6, 2, 7],  # 26 (target)
        ]
        contracts, _ = mine_internal_scaffolds(
            puzzle2,
            program2,
            min_size=3,
            max_size=6,
            max_inputs=3,
            min_slack=0,
            max_slack=3,
            target_count=0,
            include_expansions=True,
        )
        g2 = _live_graph(puzzle2, program2)
        anc2 = _ancestors(g2)
        self.assertGreater(len(contracts), 0)
        for c in contracts:
            self.assertTrue(REQUIRED_CONTRACT_FIELDS <= set(c.keys()))
            nodes = set(c["nodes"])
            inps = set(c["inputs"])
            self.assertTrue(_is_convex(nodes, inps, anc2))
            self.assertEqual(c["slack"], c["region_size"] - 1 - c["output_count"])
            self.assertEqual(c["target_count"], 0)

    def test_semantic_deduplication_prefers_base_s0(self) -> None:
        # Create a small DAG where two different subgraphs of the same size share
        # identical (inputs, outputs, region_size), e.g., symmetric or S0 vs S1,
        # and verify duplicate_semantic_count > 0 on a real puzzle (practice_0143).
        puzzle, program = _load_puzzle_and_program("practice_0143")
        contracts, stats = mine_internal_scaffolds(
            puzzle,
            program,
            min_size=5,
            max_size=12,
            max_inputs=3,
            min_slack=0,
            max_slack=3,
            target_count=0,
            include_expansions=True,
        )
        sem_keys = [(tuple(c["inputs"]), tuple(c["outputs"]), c["region_size"]) for c in contracts]
        self.assertEqual(len(sem_keys), len(set(sem_keys)), "semantic keys must be unique")
        self.assertEqual(stats["duplicate_semantic_count"], stats["discard_reasons"]["duplicate_semantic"])
        # Verify S0 contracts are never dropped in favor of S1 with the same semantic key
        s0_contracts, _ = mine_internal_scaffolds(
            puzzle,
            program,
            min_size=5,
            max_size=12,
            max_inputs=3,
            min_slack=0,
            max_slack=3,
            target_count=0,
            include_expansions=False,
        )
        s0_keys = {(tuple(c["inputs"]), tuple(c["outputs"]), c["region_size"]) for c in s0_contracts}
        returned_by_sem = {(tuple(c["inputs"]), tuple(c["outputs"]), c["region_size"]): c for c in contracts}
        for key in s0_keys:
            self.assertIn(key, returned_by_sem)
            self.assertEqual(returned_by_sem[key]["expansion_depth"], 0)

    def test_one_hop_expansion_depth_1(self) -> None:
        puzzle, program = _load_puzzle_and_program("practice_0087")
        s0_only, _ = mine_internal_scaffolds(
            puzzle,
            program,
            min_size=5,
            max_size=12,
            max_inputs=3,
            min_slack=0,
            max_slack=3,
            target_count=0,
            include_expansions=False,
        )
        with_s1, stats = mine_internal_scaffolds(
            puzzle,
            program,
            min_size=5,
            max_size=12,
            max_inputs=3,
            min_slack=0,
            max_slack=3,
            target_count=0,
            include_expansions=True,
        )
        self.assertTrue(all(c["expansion_depth"] == 0 for c in s0_only))
        self.assertGreaterEqual(len(with_s1), len(s0_only))
        s1_items = [c for c in with_s1 if c["expansion_depth"] == 1]
        self.assertGreater(len(s1_items), 0, "expected at least one S1 expansion contract")
        self.assertEqual(len(s1_items), stats["s1_returned"])
        # Verify every S1 contract satisfies all filters and convexity
        graph = _live_graph(puzzle, program)
        ancestors = _ancestors(graph)
        for c in s1_items:
            self.assertEqual(c["method"], "S1")
            self.assertIn(c["source_generator"], ("expansion_upstream", "expansion_downstream"))
            self.assertTrue(5 <= c["region_size"] <= 12)
            self.assertTrue(1 <= c["input_count"] <= 3)
            self.assertTrue(0 <= c["slack"] <= 3)
            self.assertEqual(c["target_count"], 0)
            self.assertTrue(_is_convex(set(c["nodes"]), set(c["inputs"]), ancestors))

    def test_p0_regression_practice_0143_and_practice_0087(self) -> None:
        """Mandatory P0 regression: recover both winning G9 scaffolds from pre-G9 baseline."""
        # 1) practice_0143 (pre-G9: 136 steps)
        # Winning G9 size-5 scaffold: nodes=[64, 256, 4096, 65536, 1048576],
        # inputs=[32, 1024], outputs=[64, 4096, 65536, 1048576], slack=0
        p143, prog143 = _load_puzzle_and_program("practice_0143")
        self.assertEqual(len(prog143), 136)
        c143, _ = mine_internal_scaffolds(p143, prog143)
        keys143 = {(tuple(c["inputs"]), tuple(c["outputs"]), c["region_size"]): c for c in c143}
        win143_s5 = ((32, 1024), (64, 4096, 65536, 1048576), 5)
        win143_s6 = ((32,), (64, 1024, 4096, 65536, 1048576), 6)
        self.assertIn(win143_s5, keys143, "missing winning size-5 scaffold for practice_0143")
        self.assertIn(win143_s6, keys143, "missing winning size-6 scaffold for practice_0143")
        self.assertEqual(keys143[win143_s5]["nodes"], [64, 256, 4096, 65536, 1048576])
        self.assertEqual(keys143[win143_s5]["slack"], 0)
        self.assertEqual(keys143[win143_s5]["target_count"], 0)

        # 2) practice_0087 (pre-G9: 220 steps)
        # Winning G9 size-10 scaffold: nodes=[1, 2, 4, 5, 8, 13, 32, 1024, 3328, 13312],
        # inputs=[6], outputs=[1, 4, 5, 8, 32, 1024, 3328, 13312], slack=1
        p087, prog087 = _load_puzzle_and_program("practice_0087")
        self.assertEqual(len(prog087), 220)
        c087, _ = mine_internal_scaffolds(p087, prog087)
        keys087 = {(tuple(c["inputs"]), tuple(c["outputs"]), c["region_size"]): c for c in c087}
        win087_s10 = ((6,), (1, 4, 5, 8, 32, 1024, 3328, 13312), 10)
        self.assertIn(win087_s10, keys087, "missing winning size-10 scaffold for practice_0087")
        self.assertEqual(keys087[win087_s10]["nodes"], [1, 2, 4, 5, 8, 13, 32, 1024, 3328, 13312])
        self.assertEqual(keys087[win087_s10]["slack"], 1)
        self.assertEqual(keys087[win087_s10]["target_count"], 0)

        # Verify deterministic prioritization order
        for contracts in (c143, c087):
            sort_keys = [
                (
                    c["input_count"],
                    c["slack"],
                    -c["shared_outputs"],
                    -c["private_producers"],
                    c["region_size"],
                    c["expansion_depth"],
                    c["contract_id"],
                )
                for c in contracts
            ]
            self.assertEqual(sort_keys, sorted(sort_keys))

    def test_mine_cohort_writes_jsonl_and_manifest(self) -> None:
        p143, prog143 = _load_puzzle_and_program("practice_0143")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            p_csv = tmp_dir / "puzzles.csv"
            port_csv = tmp_dir / "portfolio.csv"
            out_jsonl = tmp_dir / "contracts.jsonl"
            manifest_out = tmp_dir / "manifest.json"

            with p_csv.open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=["id", "starting_values", "targets", "value_limit"])
                w.writeheader()
                w.writerow(
                    {
                        "id": p143.id,
                        "starting_values": json.dumps(p143.starting_values),
                        "targets": json.dumps(p143.targets),
                        "value_limit": str(p143.value_limit),
                    }
                )
            with port_csv.open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=["id", "program"])
                w.writeheader()
                w.writerow({"id": p143.id, "program": json.dumps(prog143)})

            manifest = mine_cohort(p_csv, port_csv, out_jsonl, manifest_out)
            self.assertTrue(out_jsonl.is_file())
            self.assertTrue(manifest_out.is_file())
            self.assertEqual(manifest["summary"]["puzzles_total"], 1)
            self.assertEqual(manifest["summary"]["puzzles_with_contracts"], 1)
            self.assertEqual(len(manifest["outputs"]["contracts_sha256"]), 64)
            lines = out_jsonl.read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(lines), manifest["summary"]["total_contracts"])


if __name__ == "__main__":
    unittest.main()

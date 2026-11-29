"""Unit tests for Shared-Hub Arithmetic Synthesis (Agent A2)."""
from __future__ import annotations

import ast
import csv
import json
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[5]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

HUB_DIR = Path(__file__).resolve().parent
if str(HUB_DIR) not in sys.path:
    sys.path.insert(0, str(HUB_DIR))

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_partial import allocate, ordered, recipes

from shared_hub_synth import (
    canonical_graph_key,
    canonical_rule,
    compute_hub_utility,
    discover_candidate_hubs,
    eval_op,
    shortest_build_from_context,
    synthesize_for_contract,
)


class SharedHubSynthTest(unittest.TestCase):
    def test_exact_arithmetic_and_limits(self):
        # Valid operations
        self.assertEqual(eval_op("+", 3, 5, 100), 8)
        self.assertEqual(eval_op("-", 10, 3, 100), 7)
        self.assertEqual(eval_op("*", 6, 7, 100), 42)
        self.assertEqual(eval_op("/", 42, 6, 100), 7)

        # Strictly positive subtraction
        self.assertIsNone(eval_op("-", 5, 5, 100))
        self.assertIsNone(eval_op("-", 3, 5, 100))

        # Exact division without remainder
        self.assertIsNone(eval_op("/", 7, 2, 100))
        self.assertIsNone(eval_op("/", 10, 0, 100))

        # Value limit and positivity bounds
        self.assertIsNone(eval_op("+", 60, 50, 100))
        self.assertIsNone(eval_op("*", 11, 10, 100))
        self.assertIsNone(eval_op("+", 0, 5, 100))
        self.assertIsNone(eval_op("+", -1, 5, 100))
        self.assertIsNone(eval_op("+", True, 5, 100))

        # Canonicalization
        self.assertEqual(canonical_rule("+", 9, 2), ("+", 2, 9))
        self.assertEqual(canonical_rule("*", 9, 2), ("*", 2, 9))
        self.assertEqual(canonical_rule("-", 9, 2), ("-", 9, 2))
        self.assertEqual(canonical_rule("/", 9, 3), ("/", 9, 3))

        g1 = {11: ("+", 9, 2), 18: ("*", 9, 2)}
        g2 = {18: ("*", 2, 9), 11: ("+", 2, 9)}
        self.assertEqual(canonical_graph_key(g1), canonical_graph_key(g2))

    def test_shortest_build_from_context(self):
        ctx = {2, 3, 5}
        # Depth 0
        self.assertEqual(shortest_build_from_context(5, ctx, 1000), {})
        # Depth 1
        d1 = shortest_build_from_context(15, ctx, 1000)
        self.assertEqual(d1, {15: ("*", 3, 5)})
        # Depth 2: 50 = 25 + 25, 25 = 5 * 5
        d2 = shortest_build_from_context(50, ctx, 1000)
        self.assertIsNotNone(d2)
        self.assertEqual(len(d2), 2)
        self.assertIsNotNone(ordered(ctx, [50], d2))
        # Depth 3: 53 = 50 + 3
        d3 = shortest_build_from_context(53, ctx, 1000)
        self.assertIsNotNone(d3)
        self.assertEqual(len(d3), 3)
        self.assertIsNotNone(ordered(ctx, [53], d3))

    def test_hub_utility_no_double_counting(self):
        # Context = {1, 2, 3, 5}
        # Outputs = [51, 53]
        # Baseline shares producer 25 across BOTH outputs:
        #   51: 25 = 5*5, 48 = 25+23 (Wait: let's use exact valid producers!)
        #   Baseline for 51: {25: 5*5, 26: 25+1, 51: 25+26} -> 3 nodes
        #   Baseline for 53: {25: 5*5, 28: 25+3, 53: 25+28} -> 3 nodes
        #   Union of baseline producers = {25, 26, 51, 28, 53} -> size 5 (NOT 6!)
        ctx = {1, 2, 3, 5}
        baseline = {
            51: {25: ("*", 5, 5), 26: ("+", 1, 25), 51: ("+", 25, 26)},
            53: {25: ("*", 5, 5), 28: ("+", 3, 25), 53: ("+", 25, 28)},
        }
        # Hub = 50 with recipe {25: 5*5, 50: 25+25} -> C(h) = 2
        # With hub=50: 51 = 50+1 (1 node), 53 = 50+3 (1 node) -> union excl hub_dag = {51, 53} (size 2)
        # S(h) = 5 - 2 = 3 (NOT 6 - 2 = 4!)
        # U(h) = S(h) - C(h) = 3 - 2 = 1
        hub_dag = {25: ("*", 5, 5), 50: ("+", 25, 25)}
        utility, savings, cost, served, combined = compute_hub_utility(
            hub=50,
            hub_recipe_dag=hub_dag,
            outputs=[51, 53],
            context_set=ctx,
            baseline_output_dags=baseline,
            limit=1000,
        )
        self.assertEqual(served, [51, 53])
        self.assertEqual(cost, 2)
        self.assertEqual(savings, 3)
        self.assertEqual(utility, 1)
        self.assertEqual(len(combined), 4)  # {25, 50, 51, 53}
        self.assertIsNotNone(ordered(ctx, [51, 53], combined))

    def test_discovers_new_shared_hub_and_beats_separate_paths(self):
        # Synthetic multi-target puzzle where a genuinely NEW shared hub (100) beats
        # separate incumbent paths for targets [97, 102, 103, 105].
        # Starting values: [2, 3, 5]
        # Incumbent builds each target via separate non-100 paths:
        #   survivor: {10: 2*5, 12: 2+10} -> target 12 in survivor
        #   removed/region outputs: [97, 102, 103, 105]
        #   incumbent (without 100):
        #     25 = 5*5, 50 = 25+25, 52 = 50+2, 53 = 50+3, 55 = 50+5, 47 = 50-3
        #     97 = 47+50, 102 = 50+52, 103 = 50+53, 105 = 50+55  (10 regional nodes, global=12)
        #   With NEW shared hub 100 = 10*10 (1 node from frontier 10!):
        #     97 = 100-3, 102 = 100+2, 103 = 100+3, 105 = 100+5  (5 regional nodes, global=7!)
        puzzle = Puzzle("synth_hub_demo", [2, 3, 5], [12, 97, 102, 103, 105], 1000)
        survivor = {
            10: ("*", 2, 5),
            12: ("+", 2, 10),
        }
        inc_graph = {
            **survivor,
            25: ("*", 5, 5),
            50: ("+", 25, 25),
            47: ("-", 50, 3),
            52: ("+", 2, 50),
            53: ("+", 3, 50),
            55: ("+", 5, 50),
            97: ("+", 47, 50),
            102: ("+", 50, 52),
            103: ("+", 50, 53),
            105: ("+", 50, 55),
        }
        contract = {
            "survivor": survivor,
            "frontier_kept": [10],
            "outputs": [97, 102, 103, 105],
        }

        # Verify hub discovery directly finds 100 (which is NOT in incumbent!)
        hubs = discover_candidate_hubs(
            outputs=[97, 102, 103, 105],
            context_set={2, 3, 5, 10},
            limit=1000,
            incumbent_values=frozenset(inc_graph.keys()),
            max_hubs=16,
        )
        self.assertIn(100, hubs)
        self.assertNotIn(100, inc_graph)

        # Synthesize in "hubs" mode
        res = synthesize_for_contract(puzzle, inc_graph, contract, mode="hubs", cpu_budget=0.5, seed=42)
        self.assertGreater(res["metrics"]["unique_dags"], 0)
        best = res["dags"][0]
        self.assertEqual(best["global_cost"], 7)
        self.assertLess(best["global_cost"], len(inc_graph))
        self.assertIn(100, best["new_shared_hubs"])

        # Verify acyclicity, full target coverage, and replay via validate()
        order = ordered(puzzle.starting_values, puzzle.targets, best["graph"])
        self.assertIsNotNone(order)
        prog = allocate(puzzle, best["graph"], order)
        self.assertIsNotNone(prog)
        self.assertTrue(validate(puzzle, prog)["valid"])

        # Also verify B0 ("anchored_fixed") and B1 ("flexible_no_hubs") run cleanly
        for other_mode in ("anchored_fixed", "flexible_no_hubs"):
            r_other = synthesize_for_contract(puzzle, inc_graph, contract, mode=other_mode, cpu_budget=0.3, seed=42)
            self.assertGreater(r_other["metrics"]["valid_dags"], 0)
            for cand in r_other["dags"]:
                o_ord = ordered(puzzle.starting_values, puzzle.targets, cand["graph"])
                self.assertIsNotNone(o_ord)

    def test_real_practice_puzzle_contract(self):
        puzzles_csv = REPO_ROOT / "practice_puzzles.csv"
        baseline_csv = (
            REPO_ROOT
            / "experiments/research_coordination/runs/cycle_43zo97pl/validator/expanded/combined_practice.csv"
        )
        with puzzles_csv.open() as f:
            row = next(csv.DictReader(f))
        puzzle = Puzzle(
            row["id"],
            ast.literal_eval(row["starting_values"]),
            ast.literal_eval(row["targets"]),
            int(row["value_limit"]),
        )
        with baseline_csv.open() as f:
            prog = None
            for brow in csv.DictReader(f):
                if brow["id"] == puzzle.id:
                    prog = json.loads(brow["program"])
                    break
        self.assertIsNotNone(prog)

        inc_raw = recipes(puzzle, prog)
        live_order = ordered(puzzle.starting_values, puzzle.targets, inc_raw)
        self.assertIsNotNone(live_order)
        inc_graph = {v: canonical_rule(*inc_raw[v]) for v in live_order}

        # Carve out the last 3 target nodes and their exclusive producers as a region
        region_targets = [v for v in reversed(live_order) if v in set(puzzle.targets)][:3]
        # Keep everything outside the final 6 nodes of topological order as survivor
        cut = max(1, len(live_order) - 6)
        survivor_nodes = set(live_order[:cut])
        removed_nodes = set(live_order[cut:])
        # Ensure outputs include all targets in removed_nodes
        outputs = sorted(v for v in removed_nodes if v in set(puzzle.targets))
        if not outputs:
            outputs = sorted(region_targets)
            survivor_nodes -= set(outputs)

        survivor = {v: inc_graph[v] for v in survivor_nodes}
        seeds = set(puzzle.starting_values)
        # Frontier = survivor nodes referenced by removed nodes
        frontier = sorted(
            {
                opnd
                for v in removed_nodes
                for opnd in inc_graph[v][1:]
                if opnd in survivor and opnd not in seeds
            }
        )
        contract = {
            "survivor": survivor,
            "frontier_kept": frontier,
            "outputs": outputs,
        }

        res = synthesize_for_contract(puzzle, inc_graph, contract, mode="hubs", cpu_budget=0.4, seed=42)
        self.assertGreater(res["metrics"]["valid_dags"], 0)
        self.assertGreater(res["metrics"]["unique_dags"], 0)
        self.assertIsNotNone(res["metrics"]["best_global_cost"])
        self.assertLessEqual(res["metrics"]["best_global_cost"], len(inc_graph))

        # Every returned DAG must pass full acyclicity and exact target coverage
        for cand in res["dags"]:
            ord_c = ordered(puzzle.starting_values, puzzle.targets, cand["graph"])
            self.assertIsNotNone(ord_c)
            self.assertTrue(set(puzzle.targets) <= (seeds | set(cand["graph"].keys())))


if __name__ == "__main__":
    unittest.main()

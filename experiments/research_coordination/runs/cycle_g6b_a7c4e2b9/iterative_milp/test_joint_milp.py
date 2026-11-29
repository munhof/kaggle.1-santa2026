"""Unit tests for Agent A3 joint_milp.py (Iterative MILP & Global Cost Optimization)."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
for _p in (str(HERE), str(ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from joint_milp import (
    REQUIRED_RECORD_FIELDS,
    analyze_dag_cost,
    canonical_rule,
    compile_candidate,
    graph_to_rules,
    iterative_joint_optimize,
    rules_to_pool,
    solve_global_milp,
)


def _make_sample_puzzle_and_baseline():
    """Construct a synthetic puzzle where a costly incumbent can be beaten by a shared hub.

    Starting values: [2, 3, 5] (regs 0, 1, 2).
    Targets: [46, 51, 56].

    Costly incumbent DAG (7 producers):
      4  = 2 + 2    (reg 3)
      8  = 4 + 4    (reg 4)
      16 = 8 + 8    (reg 5)
      32 = 16 + 16  (reg 6)  <-- costly exclusive chain for 46 & 51
      46 = 32 + 14? Wait: let's keep exact valid steps:
      Actually:
      4  = 2 + 2    (reg 3)
      9  = 4 + 5    (reg 4)
      18 = 9 * 2    (reg 5)
      36 = 18 * 2   (reg 6)
      46 = 36 + 10? Let's make 10 = 5 * 2 (reg 7):
      46 = 36 + 10  (reg 8)
      51 = 46 + 5   (reg 9)
      56 = 51 + 5   (reg 10)
    Total incumbent: 8 instructions, 8 DAG nodes.

    Cheaper shared-hub DAG (5 producers) via hub 25 = 5 * 5, 50 = 25 * 2:
      25 = 5 * 5
      50 = 25 * 2
      46 = 50 - 4   (with 4 = 2 * 2) -> wait that's 4 + 2 = 6? Let's make an even cleaner 4-step hub:
      Targets: [27, 32, 37]
      Incumbent (7 steps):
        4  = 2 + 2
        8  = 4 + 4
        16 = 8 + 8
        24 = 16 + 8
        27 = 24 + 3
        32 = 27 + 5
        37 = 32 + 5
      Cheaper shared-hub DAG (4 steps) using hub 25 = 5 * 5:
        25 = 5 * 5
        27 = 25 + 2
        32 = 27 + 5
        37 = 32 + 5
    """
    puzzle = Puzzle(
        id="syn_hub_001",
        starting_values=[2, 3, 5],
        targets=[27, 32, 37],
        value_limit=10000,
    )
    # regs: 0->2, 1->3, 2->5
    baseline = [
        ["+", 0, 0, 3],  # reg3 = 4
        ["+", 3, 3, 4],  # reg4 = 8
        ["+", 4, 4, 5],  # reg5 = 16
        ["+", 5, 4, 6],  # reg6 = 24
        ["+", 6, 1, 7],  # reg7 = 27 (target)
        ["+", 7, 2, 8],  # reg8 = 32 (target)
        ["+", 8, 2, 9],  # reg9 = 37 (target)
    ]
    validate(puzzle, baseline)
    inc_graph = {
        4: ("+", 2, 2),
        8: ("+", 4, 4),
        16: ("+", 8, 8),
        24: ("+", 8, 16),
        27: ("+", 3, 24),
        32: ("+", 5, 27),
        37: ("+", 5, 32),
    }
    return puzzle, baseline, inc_graph


class TestAnalyzeDagCost(unittest.TestCase):
    def test_identifies_high_exclusive_cost_and_shared_nodes(self):
        # Starting values: [2, 3, 5]
        # Target 1 (40) uses costly chain 4 -> 8 -> 16 -> 32 -> 40 (where 8 is also used by Target 2? No, make 4 shared).
        # Let 4 = 2 + 2 be shared by both targets.
        # Target 1 = 35 via 7 = 4 + 3, 14 = 7 * 2, 28 = 14 * 2, 35 = 28 + 7 (exclusive chain for 35: 7, 14, 28, 35 -> cost 4)
        # Target 2 = 9 via 9 = 4 + 5 (exclusive for 9: 9 -> cost 1)
        puzzle = Puzzle(
            id="syn_cost_001",
            starting_values=[2, 3, 5],
            targets=[35, 9],
            value_limit=1000,
        )
        graph = {
            4: ("+", 2, 2),
            7: ("+", 3, 4),
            14: ("*", 2, 7),
            28: ("*", 2, 14),
            35: ("+", 7, 28),
            9: ("+", 4, 5),
        }
        analysis = analyze_dag_cost(puzzle, graph)
        nodes = analysis["nodes"]

        # 4 is used by BOTH targets (support=2), cone_size=1.
        # Removing 4 makes 4 dead; 7, 14, 28, 35, 9 are still reachable from targets if 4 is cut off
        # (only 4 itself is exclusively reachable through 4).
        self.assertEqual(nodes[4]["cone_size"], 1)
        self.assertEqual(nodes[4]["target_support"], 2)
        self.assertEqual(nodes[4]["exclusive_cost"], 1)
        self.assertFalse(nodes[4]["is_multiplicative"])

        # 35 is a target with cone {4, 7, 14, 28, 35} (size 5).
        # Removing 35 makes {7, 14, 28, 35} dead (exclusive_cost=4), because 4 is still needed by target 9.
        self.assertEqual(nodes[35]["cone_size"], 5)
        self.assertEqual(nodes[35]["exclusive_cost"], 4)
        self.assertEqual(nodes[35]["target_support"], 1)

        # 28 is a multiplicative internal anchor: cone {4, 7, 14, 28} (size 4),
        # removing 28 makes {14, 28} dead (exclusive_cost=2; 7 is still directly used by 35 = 7 + 28).
        self.assertTrue(nodes[28]["is_multiplicative"])
        self.assertEqual(nodes[28]["cone_size"], 4)
        self.assertEqual(nodes[28]["exclusive_cost"], 2)

        # 9 has exclusive_cost=1, cone_size=2.
        self.assertEqual(nodes[9]["exclusive_cost"], 1)
        self.assertEqual(nodes[9]["cone_size"], 2)

        # Top ranked node must be 35 (highest exclusive_cost=4).
        self.assertEqual(analysis["ranked_nodes"][0]["value"], 35)
        # Top ranked internal anchor must be 28 (exclusive_cost=2, multiplicative).
        self.assertEqual(analysis["ranked_anchors"][0]["value"], 28)
        # Target blocks must be non-empty and rank [35] ahead of [9].
        block_targets = [b["targets"] for b in analysis["target_blocks"]]
        self.assertIn([35], block_targets)
        self.assertIn([9], block_targets)
        self.assertLess(block_targets.index([35]), block_targets.index([9]))


class TestSolveGlobalMilp(unittest.TestCase):
    def test_finds_strictly_shorter_dag_with_shared_hub(self):
        puzzle, baseline, inc_graph = _make_sample_puzzle_and_baseline()
        rules = graph_to_rules(inc_graph) | {
            canonical_rule(25, "*", 5, 5),
            canonical_rule(27, "+", 25, 2),
        }
        pool = rules_to_pool(rules, puzzle)

        graph, stats = solve_global_milp(
            puzzle,
            pool,
            cutoff=len(baseline) - 1,
            seconds=2.0,
            anchor_values=(24, 16),
            hub_values=(25,),
        )
        self.assertIsNotNone(graph)
        self.assertEqual(stats["milp_status"], "OPTIMAL")
        self.assertEqual(len(graph), 4)
        self.assertIn(25, stats["hubs_selected"])
        self.assertEqual(stats["anchors_kept"], [])
        self.assertEqual(stats["producers_selected_by_milp"], 4)
        self.assertGreater(stats["num_vars"], 0)
        self.assertGreater(stats["num_constraints"], 0)
        self.assertGreaterEqual(stats["milp_cpu_s"], 0.0)

    def test_never_treats_frontier_anchors_as_free(self):
        # Target is 27; starting values [2, 3, 5].
        # Anchor 25 is listed in anchor_values=(25,), and rule 27 = 25 + 2 is in pool,
        # BUT 25 has NO producer in the pool!
        puzzle = Puzzle(
            id="syn_anchor_nofree_001",
            starting_values=[2, 3, 5],
            targets=[27],
            value_limit=1000,
        )
        pool_missing_anchor_prod = rules_to_pool([(27, "+", 2, 25)], puzzle)
        graph, stats = solve_global_milp(
            puzzle,
            pool_missing_anchor_prod,
            cutoff=5,
            seconds=2.0,
            anchor_values=(25,),
        )
        self.assertIsNone(graph)
        self.assertEqual(stats["milp_status"], "INFEASIBLE")

        # Now add a 3-step producer chain for anchor 25: 10=5*2, 20=10*2, 25=20+5.
        # Total global cost to reach 27 via anchor 25 is 4 (10, 20, 25, 27).
        # With cutoff=2, MILP MUST declare INFEASIBLE (cannot treat 25 as free!).
        pool_with_chain = rules_to_pool(
            [
                (10, "*", 2, 5),
                (20, "*", 2, 10),
                (25, "+", 5, 20),
                (27, "+", 2, 25),
            ],
            puzzle,
        )
        graph_tight, stats_tight = solve_global_milp(
            puzzle,
            pool_with_chain,
            cutoff=2,
            seconds=2.0,
            anchor_values=(25,),
        )
        self.assertIsNone(graph_tight)
        self.assertEqual(stats_tight["milp_status"], "INFEASIBLE")

        # With cutoff=4, MILP succeeds and pays for all 4 producers including 25's chain.
        graph_ok, stats_ok = solve_global_milp(
            puzzle,
            pool_with_chain,
            cutoff=4,
            seconds=2.0,
            anchor_values=(25,),
        )
        self.assertIsNotNone(graph_ok)
        self.assertEqual(stats_ok["milp_status"], "OPTIMAL")
        self.assertEqual(len(graph_ok), 4)
        self.assertEqual(stats_ok["anchors_kept"], [25])

    def test_rejects_cyclic_pool(self):
        # Starting values [2, 3]. Target [10].
        # Only rules form a 2-cycle: 10 = 8 + 2 and 8 = 10 - 2.
        puzzle = Puzzle(
            id="syn_cycle_001",
            starting_values=[2, 3],
            targets=[10],
            value_limit=1000,
        )
        cyclic_pool = rules_to_pool(
            [
                (10, "+", 2, 8),
                (8, "-", 10, 2),
            ],
            puzzle,
        )
        graph, stats = solve_global_milp(puzzle, cyclic_pool, cutoff=5, seconds=2.0)
        self.assertIsNone(graph)
        self.assertEqual(stats["milp_status"], "INFEASIBLE")

    def test_zero_time_returns_time_limit(self):
        puzzle, baseline, inc_graph = _make_sample_puzzle_and_baseline()
        pool = rules_to_pool(graph_to_rules(inc_graph), puzzle)
        graph, stats = solve_global_milp(puzzle, pool, cutoff=len(baseline), seconds=0.0)
        self.assertIsNone(graph)
        self.assertEqual(stats["milp_status"], "TIME_LIMIT")


class TestCompileCandidate(unittest.TestCase):
    def test_compile_candidate_end_to_end(self):
        puzzle, baseline, _ = _make_sample_puzzle_and_baseline()
        shorter_graph = {
            25: ("*", 5, 5),
            27: ("+", 2, 25),
            32: ("+", 5, 27),
            37: ("+", 5, 32),
        }
        code, winner, cpu_s, details = compile_candidate(
            puzzle, baseline, shorter_graph, s4_seconds=0.3
        )
        validate(puzzle, code)
        self.assertEqual(len(code), 4)
        self.assertLess(len(code), len(baseline))
        self.assertIn(winner, {"S0", "S1", "S3", "S4"})
        self.assertGreaterEqual(cpu_s, 0.0)
        self.assertIn("candidates", details)


class TestIterativeJointOptimize(unittest.TestCase):
    def test_iterative_convergence_and_25_metrics(self):
        puzzle, baseline, inc_graph = _make_sample_puzzle_and_baseline()
        base_rules = graph_to_rules(inc_graph)
        call_log = []

        # Iteration 0 proposes an intermediate 6-step improvement (15=3*5, 30=15*2, 27=30-3 -> 5 steps)
        # Iteration 1 proposes the 4-step hub improvement (25=5*5, 27=25+2 -> 4 steps)
        # Iteration 2 repeats an already-seen signature -> must stop without calling synth_fn again!
        def contract_fn(p, cur_graph, analysis, *, arm, iteration, seen_signatures, seed):
            if iteration == 0:
                return {
                    "region_id": "reg_A",
                    "strategy": "F1_remove",
                    "targets": [27, 32, 37],
                    "region_size": len(cur_graph),
                    "frontier_initial": [16, 24],
                    "frontier_kept": [16],
                    "frontier_removed": [24],
                    "regional_cost_before": 5,
                }
            if iteration == 1:
                return {
                    "region_id": "reg_B",
                    "strategy": "F2_hub",
                    "targets": [27, 32, 37],
                    "region_size": len(cur_graph),
                    "frontier_initial": [15, 30],
                    "frontier_kept": [],
                    "frontier_removed": [15, 30],
                    "frontier_replaced": [24],
                    "hub_candidates": [25],
                    "regional_cost_before": 4,
                }
            # Duplicate of iteration 1 signature -> should be skipped!
            return {
                "region_id": "reg_B",
                "strategy": "F2_hub",
                "targets": [27, 32, 37],
                "region_size": len(cur_graph),
                "frontier_initial": [15, 30],
                "frontier_kept": [],
                "frontier_removed": [30, 15],  # reversed order, same canonical signature!
            }

        def synth_fn(p, cur_graph, contract, *, cpu_budget, seed, arm, iteration):
            call_log.append((iteration, contract["region_id"]))
            if contract["region_id"] == "reg_A":
                # Also include commutative duplicate (3*5 and 5*3) to test deduplication
                return {
                    "rules": [
                        (15, "*", 3, 5),
                        (15, "*", 5, 3),
                        (30, "*", 15, 2),
                        (27, "-", 30, 3),
                    ],
                    "regional_cost_after": 3,
                }
            return {
                "rules": [
                    (25, "*", 5, 5),
                    (27, "+", 25, 2),
                    (27, "+", 2, 25),  # commutative duplicate
                ],
                "new_shared_hubs": [25],
                "frontier_replaced": [24],
                "regional_cost_after": 2,
            }

        with tempfile.TemporaryDirectory() as tmpdir:
            ckpt = Path(tmpdir) / "ckpt_b4.json"
            best_code, record, witnesses = iterative_joint_optimize(
                puzzle,
                baseline,
                inc_graph,
                base_rules,
                contract_fn,
                synth_fn,
                arm="B4",
                total_cpu_budget=3.0,
                max_iters=3,
                s4_seconds=0.3,
                seed=42,
                checkpoint_path=ckpt,
            )

            # Verify all 25 required fields exist in record_dict.
            for field in REQUIRED_RECORD_FIELDS:
                self.assertIn(field, record, f"Missing required metric field: {field}")

            # synth_fn called only for iter 0 and iter 1 (iter 2 duplicate signature skipped).
            self.assertEqual(call_log, [(0, "reg_A"), (1, "reg_B")])
            self.assertEqual(record["global_dag_cost_before"], 7)
            self.assertEqual(record["global_dag_cost_after"], 4)
            self.assertEqual(record["physical_length_before"], 7)
            self.assertEqual(record["physical_length_after"], 4)
            self.assertEqual(record["validation_status"], "VALID")
            self.assertIn(record["scheduler_winner"], {"S0", "S1", "S3", "S4"})
            self.assertIn(25, record["new_shared_hubs"])
            # 5 canonical new rules: (15,*,3,5), (30,*,2,15), (27,-,30,3), (25,*,5,5), (27,+,2,25)
            self.assertEqual(record["new_producers"], 5)
            self.assertEqual(len(witnesses), 2)
            validate(puzzle, best_code)

            # Checkpoint file must exist and allow instant reload.
            self.assertTrue(ckpt.is_file())
            saved_data = json.loads(ckpt.read_text(encoding="utf-8"))
            self.assertTrue(saved_data["completed"])

            call_log.clear()
            reloaded_code, reloaded_record, _ = iterative_joint_optimize(
                puzzle,
                baseline,
                inc_graph,
                base_rules,
                contract_fn,
                synth_fn,
                arm="B4",
                total_cpu_budget=3.0,
                max_iters=3,
                s4_seconds=0.3,
                seed=42,
                checkpoint_path=ckpt,
            )
            self.assertEqual(call_log, [])  # Loaded from completed checkpoint
            self.assertEqual(reloaded_code, best_code)
            self.assertEqual(reloaded_record, record)

    def test_preserves_incumbent_when_only_regional_cost_drops(self):
        puzzle, baseline, inc_graph = _make_sample_puzzle_and_baseline()
        base_rules = graph_to_rules(inc_graph)

        def contract_fn(p, cur_graph, analysis, **kwargs):
            return {
                "region_id": "reg_fake_save",
                "strategy": "F0",
                "targets": [27],
                "region_size": 5,
                "frontier_initial": [24],
                "frontier_kept": [24],
                "frontier_removed": [],
                "regional_cost_before": 5,
            }

        def synth_fn(p, cur_graph, contract, **kwargs):
            # Claims regional_cost_after=1, but adds no globally cheaper rules!
            return {
                "rules": [(27, "+", 24, 3)],  # already in inc_graph
                "regional_cost_after": 1,
            }

        best_code, record, witnesses = iterative_joint_optimize(
            puzzle,
            baseline,
            inc_graph,
            base_rules,
            contract_fn,
            synth_fn,
            arm="B0",
            total_cpu_budget=1.5,
            max_iters=3,  # B0 is single-pass -> must run 1 iter only
            s4_seconds=0.2,
        )
        self.assertEqual(best_code, baseline)
        self.assertEqual(record["scheduler_winner"], "original")
        self.assertEqual(record["global_dag_cost_before"], record["global_dag_cost_after"])
        self.assertEqual(record["physical_length_before"], record["physical_length_after"])
        self.assertEqual(record["milp_status"], "INFEASIBLE")
        self.assertEqual(record["validation_status"], "VALID")
        self.assertEqual(witnesses, [])


if __name__ == "__main__":
    unittest.main()

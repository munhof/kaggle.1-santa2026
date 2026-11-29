"""Unit tests for the S4 Beam Compiler (register pressure, eviction, rematerialization, replay)."""
from __future__ import annotations

import csv
import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
for p in (str(ROOT), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_partial import ordered
from scripts.dag_scheduling_experiment import trace
from s4_beam_compiler import _exact_remat_cost, build_dag_context, s4_compile


class TestS4BeamCompiler(unittest.TestCase):
    def test_simple_zero_spill_dag(self) -> None:
        """Small DAG compiles with 0 recomputations and passes independent validate()."""
        p = Puzzle("syn_simple", [2, 3], [25, 36], 10**6)
        graph = {
            5: ("+", 2, 3),
            6: ("*", 2, 3),
            25: ("*", 5, 5),
            36: ("*", 6, 6),
        }
        code, info = s4_compile(p, graph, beam_width=8, cpu_budget=2.0)
        validate(p, code)
        self.assertEqual(len(code), len(graph))
        self.assertEqual(info["reemissions"], 0)
        self.assertTrue(info["validated"])

    def test_exact_48_register_inplace_reuse(self) -> None:
        """At exact 48-register pressure, last-use in-place overwrite avoids spilling."""
        # Start with 2 seeds: 1 and 2. Create 46 distinct live values (total 48 live with seeds 1, 2),
        # then combine them pairwise to reach a single target.
        seeds = [1, 2]
        graph: dict[int, tuple[str, int, int]] = {}
        vals = [1, 2]
        cur = 2
        # Build 46 chain nodes: 3..48 (all using seed 1 so seed 1 stays live)
        for i in range(46):
            nxt = cur + 1
            graph[nxt] = ("+", cur, 1)
            vals.append(nxt)
            cur = nxt
        # Now combine all 48 values sequentially using '+' so all 46 intermediates are live at once
        # Wait: to force 47 live simultaneously, make a tree or fold over all 46 values + seeds
        acc = vals[0] + vals[1]  # 3 is already in graph; use distinct large sum
        # Use pairwise sums from 48 down to avoid collisions
        prev = 48
        # Build unique values > 100 by summing all 48 values into a single accumulator
        # First step uses 48 + 47 = 95 (last use of 48 and 47!)
        acc_val = 48 + 47
        graph[acc_val] = ("+", 48, 47)
        for v in range(46, 0, -1):
            nxt = acc_val + v
            graph[nxt] = ("+", acc_val, v)
            acc_val = nxt

        p = Puzzle("syn_48_exact", seeds, [acc_val], 10**9)
        self.assertIsNotNone(ordered(p.starting_values, p.targets, graph))
        code, info = s4_compile(p, graph, beam_width=8, cpu_budget=3.0)
        validate(p, code)
        self.assertEqual(len(code), len(graph))
        self.assertEqual(info["reemissions"], 0)

    def test_forced_spill_eviction_and_rematerialization(self) -> None:
        """DAG with >48 simultaneously live values forces eviction and exact rematerialization."""
        # Create 54 distinct values from seed 1 (2..55), then force ALL 54 to be used AFTER
        # all 54 are created (by making a target depend on 55, and another chain depend on 2..54
        # ONLY after 55 is combined with 2, etc.).
        # Even cleaner: build 52 values v_k = 1 + ... = k+1 (k=1..52), then compute:
        #   anchor = 53 * 53 = 2809
        #   for k in 2..52: acc = acc + k  (starting from anchor)
        # Wait: in a topological order, we can compute k, add it to acc immediately!
        # To FORCE > 48 live simultaneously, every value v_1..v_52 must be used in BOTH
        # phase A (after all are created? No, a bipartite K_{2, 50} still allows streaming!).
        # To genuinely force > 48 live values simultaneously in ANY topological order:
        # Build a chain a_1..a_52 where a_k depends on a_{k-1}, AND a second chain b_1..b_52
        # where b_1 depends on a_52 and a_1, b_2 depends on b_1 and a_2, ..., b_52 depends on b_51 and a_52!
        # Because b_1 depends on a_52, ALL of a_1..a_52 MUST be computed before b_1,
        # and ALL of a_1..a_51 are still needed by b_1..b_51! That forces >= 52 live values in EVERY topo order!
        seeds = [1, 2]
        graph: dict[int, tuple[str, int, int]] = {}
        # a_0 = 2 (seed), a_k = a_{k-1} + 1 = k + 2 for k = 1..52 (values 3..54)
        a_nodes = [2]
        for k in range(1, 53):
            v = k + 2
            graph[v] = ("+", a_nodes[-1], 1)
            a_nodes.append(v)
        # Now b_0 = a_52 * a_52 = 54 * 54 = 2916 (depends on a_52, so all a_1..a_52 must precede b_0!)
        cur_b = a_nodes[-1] * a_nodes[-1]
        graph[cur_b] = ("*", a_nodes[-1], a_nodes[-1])
        # b_k = b_{k-1} + a_k for k = 1..51 (forces all 51 values a_1..a_51 to be live at b_0!)
        for k in range(1, 52):
            nxt_b = cur_b + a_nodes[k]
            graph[nxt_b] = ("+", cur_b, a_nodes[k])
            cur_b = nxt_b

        p = Puzzle("syn_forced_spill", seeds, [cur_b], 10**9)
        self.assertIsNotNone(ordered(p.starting_values, p.targets, graph))
        code, info = s4_compile(p, graph, beam_width=8, cpu_budget=5.0)
        validate(p, code)
        rows = trace(p, graph, code)
        reemissions = sum(1 for r in rows if r["recomputation"])
        self.assertGreater(reemissions, 0, "Expected unavoidable recomputations when >48 values are simultaneously live")
        self.assertEqual(len(code), len(graph) + reemissions)
        self.assertLessEqual(
            max(r["register_pressure"] for r in rows),
            48,
            "Physical register pressure must never exceed 48",
        )

    def test_exact_remat_cost_prefers_1_step_over_deep_cone(self) -> None:
        """Verify _exact_remat_cost returns 1 for 1-step remat and >1 for deep cone."""
        p = Puzzle("syn_remat_cost", [2, 3], [20], 10**6)
        graph = {
            5: ("+", 2, 3),   # 1-step from seeds {2, 3}
            10: ("+", 5, 5),  # 2-step if 5 is evicted, 1-step if 5 is resident
            20: ("+", 10, 10),
        }
        ctx = build_dag_context(p, graph)
        seed_res = ctx.seed_mask
        id5 = ctx.val_to_id[5]
        id10 = ctx.val_to_id[10]
        id20 = ctx.val_to_id[20]
        self.assertEqual(_exact_remat_cost(ctx, id5, seed_res), 1)
        self.assertEqual(_exact_remat_cost(ctx, id10, seed_res), 2)
        self.assertEqual(_exact_remat_cost(ctx, id20, seed_res), 3)
        self.assertEqual(_exact_remat_cost(ctx, id10, seed_res | (1 << id5)), 1)

    def test_exported_s4_improved_csv_if_present(self) -> None:
        """If s4_improved.csv exists, independently validate every exported program and strict improvement."""
        improved_csv = HERE / "s4_improved.csv"
        if not improved_csv.is_file():
            self.skipTest("s4_improved.csv not yet generated")

        puzzles_path = ROOT / "practice_puzzles.csv"
        baseline_path = ROOT / "experiments/research_coordination/runs/cycle_gemini_d4_milp/a4_validator/final/combined_practice.csv"
        with puzzles_path.open() as fp:
            puzzles = {r["id"]: Puzzle.from_dict(r) for r in csv.DictReader(fp)}
        with baseline_path.open() as fp:
            baselines = {r["id"]: json.loads(r["program"]) for r in csv.DictReader(fp)}

        count = 0
        with improved_csv.open() as fp:
            for row in csv.DictReader(fp):
                pid = row["id"]
                code = json.loads(row["program"])
                validate(puzzles[pid], code)
                self.assertLess(len(code), len(baselines[pid]), f"{pid} did not strictly improve over baseline")
                count += 1
        self.assertGreaterEqual(count, 1, "Expected at least one strictly improved program")


if __name__ == "__main__":
    unittest.main()

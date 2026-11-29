"""Unit tests for G12 Subagent A3: Incumbent-Guided Macro & Bidirectional Search.

Tests:
  1. C++20 guided_mitm compilation with -Wall -Wextra (0 warnings).
  2. __int128 overflow safety with large values (a*b > 2^63-1).
  3. Zero free backward values & strict forward verification.
  4. Multi-target shared-hub discovery (finds new shared hub & beats naive cost).
  5. guided_synthesizer.py on a real practice puzzle with synthetic +3..+6
     structural degradation, verifying combined_guided recovers Delta_D < 0,
     plus schema & ablation mode checks (unguided, cost_guided, reuse_guided, combined_guided).
"""

from __future__ import annotations

import ast
import csv
import json
import subprocess
import sys
import unittest
from pathlib import Path

_THIS_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _THIS_DIR.parents[4]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from elf_calculator.constructors.elf_baselines import Puzzle
from scripts.experimental_recipe_transfer import checked

from experiments.research_coordination.runs.cycle_g12_gap01.guided_search.guided_synthesizer import (
    BINARY_PATH,
    SOURCE_PATH,
    canonicalize_and_verify_dag,
    extract_incumbent_graph,
    run_guided_mitm,
    synthesize_guided,
)


def _strict_replay(starting_values, targets, value_limit, producers):
    """Independent Python forward-only verifier (zero free backward values)."""
    known = set(int(x) for x in starting_values)
    for v, op, a, b in producers:
        v, a, b = int(v), int(a), int(b)
        assert 1 <= v <= value_limit, f"v={v} out of range"
        assert v not in known, f"duplicate production of {v}"
        assert a in known and b in known, f"free backward value used: a={a}, b={b} -> {v}"
        res = checked(op, a, b, value_limit)
        assert res == v, f"arithmetic mismatch: {a} {op} {b} = {res} != {v}"
        known.add(v)
    for t in targets:
        assert int(t) in known, f"missing target {t}"


class TestGuidedMitmCpp(unittest.TestCase):
    def test_01_compile_zero_warnings(self):
        cmd = [
            "g++",
            "-std=c++20",
            "-O3",
            "-march=native",
            "-Wall",
            "-Wextra",
            "-o",
            str(BINARY_PATH),
            str(SOURCE_PATH),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, f"Compile failed:\n{proc.stderr}")
        self.assertEqual(proc.stderr.strip(), "", f"Expected 0 compiler warnings, got:\n{proc.stderr}")

    def test_02_int128_overflow_safety(self):
        # Starting values around 4e9: a * b ~ 1.6e19 > INT64_MAX (9.22e18)!
        # Value limit 5e15: must NOT overflow int64_t during multiplication checks.
        s1 = 4_000_000_001
        s2 = 4_000_000_003
        limit = 5_000_000_000_000_000
        # Target = (s1 + s2) * 2 = 16_000_000_008 (achievable in 2 ops: s1+s2, then double)
        t1 = (s1 + s2) * 2
        res = run_guided_mitm(
            [s1, s2],
            [t1],
            limit,
            cost_bound=4,
            margin=2,
            budget_ms=200,
            mode="combined_guided",
            max_candidates=4,
        )
        self.assertEqual(res["status"], "ok")
        self.assertGreaterEqual(len(res["candidates"]), 1)
        best = res["candidates"][0]
        self.assertLessEqual(best["cost"], 2)
        _strict_replay([s1, s2], [t1], limit, best["producers"])

    def test_03_zero_free_backward_values(self):
        # Impossible target within tiny cost bound (e.g. cost_bound=1, margin=0 for prime 997 from [2, 3])
        res = run_guided_mitm(
            [2, 3],
            [997],
            10_000,
            cost_bound=1,
            margin=0,
            budget_ms=100,
            mode="cost_guided",
            max_candidates=4,
        )
        # Must emit 0 candidates rather than hallucinating a free backward value!
        self.assertEqual(len(res["candidates"]), 0)

    def test_04_multi_target_shared_hub_discovery(self):
        # Starting values: [2, 3, 5]
        # Targets: [140, 210, 350] -> hidden non-target shared hub h = 70 = (2*5) * (2+5) = 10 * 7
        # 10=2*5, 7=2+5, 70=10*7 (3 ops), then 140=70*2, 210=70*3, 350=70*5 => 6 ops total with shared hub 70!
        # Without shared hub 70 (or 35), building 140, 210, 350 independently costs >= 9 ops.
        start = [2, 3, 5]
        targets = [140, 210, 350]
        limit = 100_000
        res = run_guided_mitm(
            start,
            targets,
            limit,
            cost_bound=9,
            margin=2,
            budget_ms=300,
            mode="combined_guided",
            max_candidates=6,
        )
        self.assertEqual(res["status"], "ok")
        self.assertGreaterEqual(len(res["candidates"]), 1)
        best = res["candidates"][0]
        for cand in res["candidates"]:
            _strict_replay(start, targets, limit, cand["producers"])
        self.assertLessEqual(best["cost"], 7, f"Expected <= 7 ops via shared hub, got {best}")
        self.assertGreaterEqual(best["shared_hubs"], 1, f"Expected shared hub discovery, got {best}")


class TestGuidedSynthesizer(unittest.TestCase):
    def _load_practice_puzzle_and_incumbent(self, target_id: str = "practice_0001"):
        puzzles_path = _REPO_ROOT / "practice_puzzles.csv"
        portfolio_path = (
            _REPO_ROOT
            / "experiments/research_coordination/runs/cycle_g11_macro01/portfolios/practice.csv"
        )
        row = None
        with open(puzzles_path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r["id"] == target_id:
                    row = r
                    break
        assert row is not None, f"Puzzle {target_id} not found"
        puzzle = Puzzle(
            id=row["id"],
            starting_values=[int(x) for x in ast.literal_eval(row["starting_values"])],
            targets=[int(x) for x in ast.literal_eval(row["targets"])],
            value_limit=int(row["value_limit"]),
        )
        prog = None
        with open(portfolio_path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r["id"] == target_id:
                    prog = json.loads(r["program"])
                    break
        assert prog is not None, f"Incumbent for {target_id} not found"
        return puzzle, prog

    def test_05_recover_negative_gap_on_degraded_practice_puzzle(self):
        # Load a real practice puzzle and degrade one target's derivation by +4..+6 LIVE ops
        # (zero dead ops: every added node is genuinely used by the target!)
        puzzle, prog = self._load_practice_puzzle_and_incumbent("practice_0001")
        live_graph, live_prods = extract_incumbent_graph(puzzle, prog)
        orig_cost = len(live_prods)

        # Pick a live target t that has NO other consumers (a leaf target) and replace its
        # producer with a bloated live chain of +4..+6 ops:
        # e.g., build t via t = (t - 4) + 1 + 1 + 1 + 1 (if 1 is available, or build 1 = s/s)
        consumers = {v: set() for v in live_graph}
        for v, (_op, a, b) in live_graph.items():
            if a in consumers:
                consumers[a].add(v)
            if b in consumers:
                consumers[b].add(v)

        leaf_targets = [
            t for t in puzzle.targets
            if t in live_graph and len(consumers[t]) == 0 and t > 20
        ]
        self.assertTrue(len(leaf_targets) >= 1, "Need at least one leaf target to degrade")
        t_deg = leaf_targets[0]

        # Build degraded graph: keep all nodes needed for other targets, then build t_deg
        # via a bloated live chain that costs +4..+6 more than original!
        other_targets = [t for t in puzzle.targets if t != t_deg]
        from elf_calculator.optimizers.elf_partial import ordered

        initial = set(puzzle.starting_values)
        surv_order = ordered(initial, other_targets, live_graph)
        assert surv_order is not None
        deg_graph = {v: live_graph[v] for v in surv_order}
        avail = set(initial) | set(surv_order)

        # Ensure 1 is available
        if 1 not in avail:
            s0 = min(avail)
            deg_graph[1] = ("/", s0, s0)
            avail.add(1)

        # Start from the original producer of t_deg's ancestors if needed, or simpler:
        # Take the original live_graph, rename t_deg's final op? No, values are unique in DAG!
        # Instead: keep t_deg's original operands by keeping all ancestors of t_deg except t_deg,
        # compute a bloated chain: pick an available value close to t_deg or use original (op, a, b)
        # Wait: if we do t_deg - 5, t_deg - 4, ..., t_deg - 1, t_deg:
        # First compute t_deg - 5 from t_deg's original recipe? We can't compute t_deg first because
        # DAG values are unique! Instead, build a bloated chain for t_deg from scratch using
        # base-2 + extra +1 steps so it is strictly live and +4..+6 ops longer than orig_cost!
        # Specifically: pick an original operand `a` or build `base = t_deg - 5` using binary,
        # then add 1 five times: (t_deg-5)+1 -> (t_deg-4)+1 -> ... -> t_deg.
        # Even cleaner: find an available value `u` or original parent `p` and add 5 steps!
        # Let's check the original recipe for t_deg:
        orig_op, orig_a, orig_b = live_graph[t_deg]
        # Keep all ancestors of orig_a and orig_b
        for anc_root in (orig_a, orig_b):
            if anc_root not in avail:
                sub_ord = ordered(initial, [anc_root], live_graph)
                assert sub_ord is not None
                for v in sub_ord:
                    if v not in avail:
                        deg_graph[v] = live_graph[v]
                        avail.add(v)

        # Now orig_a and orig_b are in avail, so t_deg = orig_a orig_op orig_b is 1 op away!
        # Replace that 1 op with a 6-op live chain (net +5 structural degradation!):
        # If orig_op == '+' and orig_b > 6: compute b1 = orig_b - 1, ..., b5 = orig_b - 5,
        # then acc0 = orig_a + b5, acc1 = acc0 + 1, ..., t_deg = acc4 + 1 (wait: b1..b4 would be dead!).
        # To have ZERO dead ops, chain sequentially:
        # b1 = orig_b - 1 (live: used by b2), b2 = b1 - 1 (live: used by b3), b3 = b2 - 1 (used by acc0),
        # acc0 = orig_a + b3 (used by acc1), acc1 = acc0 + 1 (used by acc2), acc2 = acc1 + 1 (used by t_deg),
        # t_deg = acc2 + 1! Every single intermediate is used! Net +6 ops!
        # Generalize for any orig_op: if orig_op == '*', e.g. pick a leaf target with '+' or '-' or '*'.
        chosen = None
        for cand_t in leaf_targets:
            op_c, a_c, b_c = live_graph[cand_t]
            if op_c in ("+", "-") and b_c > 10 and a_c > 10:
                chosen = (cand_t, op_c, a_c, b_c)
                break
        if chosen is None:
            # Fallback: any leaf target, do binary + 5x(+1)
            cand_t = leaf_targets[0]
            op_c, a_c, b_c = live_graph[cand_t]
            chosen = (cand_t, op_c, a_c, b_c)

        t_deg, op_c, a_c, b_c = chosen
        # Rebuild deg_graph for chosen t_deg
        other_targets = [t for t in puzzle.targets if t != t_deg]
        surv_order = ordered(initial, other_targets, live_graph)
        assert surv_order is not None
        deg_graph = {v: live_graph[v] for v in surv_order}
        avail = set(initial) | set(surv_order)
        for anc_root in (a_c, b_c):
            if anc_root not in avail:
                sub_ord = ordered(initial, [anc_root], live_graph)
                assert sub_ord is not None
                for v in sub_ord:
                    if v not in avail:
                        deg_graph[v] = live_graph[v]
                        avail.add(v)
        if 1 not in avail:
            s0 = min(avail)
            deg_graph[1] = ("/", s0, s0)
            avail.add(1)

        if op_c == "+":
            # Chain: b1 = b_c - 1, b2 = b1 - 1, b3 = b2 - 1,
            # acc0 = a_c + b3, acc1 = acc0 + 1, acc2 = acc1 + 1, t_deg = acc2 + 1
            cur = b_c
            for _ in range(3):
                nxt = cur - 1
                if nxt not in avail:
                    deg_graph[nxt] = ("-", cur, 1)
                    avail.add(nxt)
                cur = nxt
            acc = a_c + cur
            if acc not in avail:
                deg_graph[acc] = ("+", a_c, cur)
                avail.add(acc)
            for _ in range(3):
                nxt = acc + 1
                if nxt not in avail:
                    deg_graph[nxt] = ("+", acc, 1)
                    avail.add(nxt)
                acc = nxt
            self.assertEqual(acc, t_deg)
        elif op_c == "-":
            # Chain: a1 = a_c - 1, a2 = a1 - 1, a3 = a2 - 1,
            # acc0 = a3 - b_c, acc1 = acc0 + 1, acc2 = acc1 + 1, t_deg = acc2 + 1
            cur = a_c
            for _ in range(3):
                nxt = cur - 1
                if nxt not in avail:
                    deg_graph[nxt] = ("-", cur, 1)
                    avail.add(nxt)
                cur = nxt
            acc = cur - b_c
            if acc not in avail:
                deg_graph[acc] = ("-", cur, b_c)
                avail.add(acc)
            for _ in range(3):
                nxt = acc + 1
                if nxt not in avail:
                    deg_graph[nxt] = ("+", acc, 1)
                    avail.add(nxt)
                acc = nxt
            self.assertEqual(acc, t_deg)
        else:
            # Multiply/divide: add 5x(+1) to a_c? Simpler: build t_deg - 4 via orig? No, add +1 chain from t_deg-4
            # Just pick another practice puzzle if needed, but practice_0000 has '+'/'-' leaf targets.
            self.fail(f"Unexpected op_c={op_c} for {t_deg}")

        deg_prods = canonicalize_and_verify_dag(puzzle, deg_graph)
        deg_cost = len(deg_prods)
        self.assertGreaterEqual(
            deg_cost - orig_cost,
            3,
            f"Expected >= +3 degradation, got {deg_cost} vs {orig_cost}",
        )

        # Run combined_guided and verify it recovers a strictly negative structural_gap < 0!
        res = synthesize_guided(
            puzzle,
            deg_prods,
            mode="combined_guided",
            budget_s=1.5,
            margin=4,
            max_candidates=8,
        )
        self.assertIsNotNone(res["best_structural_gap"])
        self.assertLess(
            res["best_structural_gap"],
            0,
            f"Expected combined_guided to recover Delta_D < 0, got {res['best_structural_gap']}",
        )

        # Verify standardized candidate schema & strict forward replay on all emitted candidates
        required_keys = {
            "puzzle_id",
            "method",
            "strategy",
            "producers",
            "global_dag_cost",
            "incumbent_dag_cost",
            "structural_gap",
            "shared_hubs",
            "private_producers",
            "useful_overlap",
            "candidate_hash",
            "cpu_seconds",
        }
        for cand in res["candidates"]:
            self.assertTrue(required_keys.issubset(cand.keys()))
            self.assertEqual(cand["incumbent_dag_cost"], deg_cost)
            self.assertEqual(cand["structural_gap"], cand["global_dag_cost"] - deg_cost)
            _strict_replay(puzzle.starting_values, puzzle.targets, puzzle.value_limit, cand["producers"])

    def test_06_all_four_ablation_modes(self):
        # Quick smoke test of all 4 ablation modes on a tiny synthetic puzzle
        puzzle = Puzzle(
            id="synthetic_ablation",
            starting_values=[2, 3, 5],
            targets=[69, 71, 140],
            value_limit=100_000,
        )
        # Deliberately suboptimal incumbent (10 ops, no shared hub 70)
        # 1=3-2, 4=2+2, 6=3+3, 10=2*5, 14=10+4, 60=6*10, 69=60+9 (9=6+3), 71=69+2, 140=14*10
        inc_prods = [
            [4, "+", 2, 2],
            [6, "+", 3, 3],
            [9, "+", 6, 3],
            [10, "*", 2, 5],
            [14, "+", 10, 4],
            [60, "*", 6, 10],
            [69, "+", 60, 9],
            [71, "+", 69, 2],
            [140, "*", 14, 10],
        ]
        for mode in ("unguided", "cost_guided", "reuse_guided", "combined_guided"):
            res = synthesize_guided(
                puzzle,
                inc_prods,
                mode=mode,
                budget_s=0.4,
                margin=3,
                max_candidates=5,
            )
            self.assertEqual(res["mode"], mode)
            self.assertGreaterEqual(res["num_candidates"], 1, f"Mode {mode} emitted 0 candidates")
            for cand in res["candidates"]:
                _strict_replay(puzzle.starting_values, puzzle.targets, puzzle.value_limit, cand["producers"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

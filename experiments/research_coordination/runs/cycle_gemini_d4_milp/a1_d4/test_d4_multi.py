"""Unit tests for A1 Multi-Target D4 DAG-LNS engine and runner."""
from __future__ import annotations

import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[4]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_partial import ordered
from elf_calculator.optimizers.elf_schedule_select import select_schedule
from run_d4 import CPP_SOURCE, DEFAULT_BINARY, ensure_d4_binary, run_dataset, serialize_d4_input


def _run_engine(binary: Path, payload: str) -> tuple[list[dict], dict]:
    proc = subprocess.run(
        [str(binary)],
        input=payload,
        capture_output=True,
        text=True,
        check=True,
        timeout=20.0,
    )
    msgs = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    assert msgs and msgs[-1]["type"] == "summary", f"Unexpected output: {proc.stdout}"
    cands = [m for m in msgs[:-1] if m["type"] == "candidate"]
    return cands, msgs[-1]


def _compile_dag_naive(puzzle: Puzzle, graph: dict[int, tuple[str, int, int]]) -> list[list]:
    """Compile a small acyclic DAG into a valid program using fresh registers."""
    order = ordered(set(puzzle.starting_values), puzzle.targets, graph)
    assert order is not None
    reg_of = {v: i for i, v in enumerate(puzzle.starting_values)}
    next_reg = len(puzzle.starting_values)
    prog: list[list] = []
    for v in order:
        op, a, b = graph[v]
        dst = next_reg
        next_reg += 1
        assert dst < puzzle.registers
        prog.append([op, reg_of[a], reg_of[b], dst])
        reg_of[v] = dst
    return prog


def _make_shared_hub_puzzle() -> tuple[Puzzle, dict[int, tuple[str, int, int]]]:
    """Synthetic DAG with two shared auxiliaries (h1=326, h2=330) built via disjoint
    2-op chains, where single-target D4 cannot improve either auxiliary alone, but
    paired multi-target D4 discovers shared hub H = 17 * 19 = 323 and saves 1 node."""
    seeds = [3, 7, 11, 13, 17, 19, 29, 35, 47]
    # Disjoint private producers:
    # p1 = 19 * 19 = 361, h1 = 361 - 35 = 326
    # p2 = 13 * 29 = 377, h2 = 377 - 47 = 330
    # Shared hub optimal replacement: H = 17 * 19 = 323 -> h1 = 323 + 3, h2 = 323 + 7 (3 ops vs 4 ops)
    graph = {
        361: ("*", 19, 19),
        326: ("-", 361, 35),
        377: ("*", 13, 29),
        330: ("-", 377, 47),
        4238: ("*", 326, 13),  # t1 (consumes h1)
        5542: ("*", 326, 17),  # t2 (consumes h1)
        4290: ("*", 330, 13),  # t3 (consumes h2)
        5610: ("*", 330, 17),  # t4 (consumes h2)
    }
    puzzle = Puzzle(
        id="synthetic_hub_001",
        starting_values=seeds,
        targets=[4238, 5542, 4290, 5610],
        value_limit=10_000_000,
        registers=48,
    )
    return puzzle, graph


class TestD4Multi(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.bin_meta = ensure_d4_binary(DEFAULT_BINARY)
        cls.binary = Path(cls.bin_meta["binary_path"])

    def test_a_cpp_compiles_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_bin = Path(tmp) / "dag_lns_d4_multi_test"
            proc = subprocess.run(
                ["g++", "-O3", "-std=c++20", "-Wall", "-Wextra", "-o", str(out_bin), str(CPP_SOURCE)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, msg=f"Compilation failed:\n{proc.stderr}")
            self.assertTrue(out_bin.exists())

    def test_b_multitarget_shared_hub_beats_single_target_d4(self) -> None:
        puzzle, graph = _make_shared_hub_puzzle()
        initial_order = ordered(set(puzzle.starting_values), puzzle.targets, graph)
        self.assertIsNotNone(initial_order)
        self.assertEqual(len(initial_order), 8)

        # Single-target D4 only (D4_MULTI disabled, D1-D3 disabled): must fail to improve
        payload_single = serialize_d4_input(
            puzzle,
            graph,
            seconds=1.0,
            seed=42,
            delta=0,
            enable_d1_d3=False,
            enable_d4=True,
            enable_d4_multi=False,
            enable_plateau=False,
        )
        cands_single, sum_single = _run_engine(self.binary, payload_single)
        self.assertEqual(sum_single["initial_dag_nodes"], 8)
        self.assertEqual(sum_single["best_dag_nodes"], 8, "Single-target D4 should not improve this DAG")
        self.assertEqual(len(cands_single), 0)

        # Multi-target D4 (D4 + D4_MULTI enabled, D1-D3 disabled): must find shared hub H=323 -> 7 nodes
        payload_multi = serialize_d4_input(
            puzzle,
            graph,
            seconds=1.5,
            seed=42,
            delta=0,
            enable_d1_d3=False,
            enable_d4=True,
            enable_d4_multi=True,
            enable_plateau=False,
        )
        cands_multi, sum_multi = _run_engine(self.binary, payload_multi)
        self.assertGreater(sum_multi["d4_multi_tries"], 0)
        self.assertEqual(sum_multi["initial_dag_nodes"], 8)
        self.assertLess(sum_multi["best_dag_nodes"], 8, f"Expected reduction via shared hub, got {sum_multi}")
        best_cand = min(cands_multi, key=lambda c: c["dag_nodes"])
        cand_graph = {int(v): (str(op), int(a), int(b)) for v, op, a, b in best_cand["recipes"]}
        cand_order = ordered(set(puzzle.starting_values), puzzle.targets, cand_graph)
        self.assertIsNotNone(cand_order)
        self.assertEqual(len(cand_order), best_cand["dag_nodes"])

        # Verify a new shared hub (consumed by >= 2 nodes, absent from original graph) was introduced
        uses: dict[int, int] = {}
        for _, a, b in cand_graph.values():
            uses[a] = uses.get(a, 0) + 1
            if b != a:
                uses[b] = uses.get(b, 0) + 1
        new_hubs = [v for v in cand_graph if v not in graph and uses.get(v, 0) >= 2]
        self.assertTrue(
            best_cand["used_hub"] or len(new_hubs) > 0,
            f"Expected new shared hub in {cand_graph}",
        )

        # Compile and validate via independent validator
        prog_init = _compile_dag_naive(puzzle, graph)
        validate(puzzle, prog_init)
        prog_new, _ = select_schedule(puzzle, prog_init, cand_graph)
        info = validate(puzzle, prog_new)
        self.assertLess(info["steps"], len(prog_init))

    def test_c_downstream_descendant_cycle_protection(self) -> None:
        # h1=326 has downstream consumer d1=326+3=329; d1-3=326 would be a 1-op cycle if not protected!
        # h2=330 has downstream consumer d2=330+7=337; d2-7=330 would be a 1-op cycle if not protected!
        seeds = [3, 7, 11, 13, 17, 19, 29, 35, 47]
        graph = {
            361: ("*", 19, 19),
            326: ("-", 361, 35),     # shared aux h1
            329: ("+", 326, 3),      # downstream consumer of h1 (tempting 1-op cycle!)
            3619: ("*", 329, 11),    # target 1 (transitive descendant of h1)
            4238: ("*", 326, 13),    # target 2 (direct consumer of h1)
            377: ("*", 13, 29),
            330: ("-", 377, 47),     # shared aux h2
            337: ("+", 330, 7),      # downstream consumer of h2 (tempting 1-op cycle!)
            3707: ("*", 337, 11),    # target 3 (transitive descendant of h2)
            4290: ("*", 330, 13),    # target 4 (direct consumer of h2)
        }
        puzzle = Puzzle(
            id="synthetic_cycle_001",
            starting_values=seeds,
            targets=[3619, 4238, 3707, 4290],
            value_limit=10_000_000,
            registers=48,
        )

        payload = serialize_d4_input(
            puzzle,
            graph,
            seconds=1.5,
            seed=7,
            delta=1,
            enable_d1_d3=False,
            enable_d4=True,
            enable_d4_multi=True,
            enable_plateau=True,
        )
        cands, summary = _run_engine(self.binary, payload)
        self.assertEqual(summary["invalid_cycle"], 0, f"Detected cycle in D4_MULTI: {summary}")
        self.assertGreater(len(cands), 0)
        for c in cands:
            cg = {int(v): (str(op), int(a), int(b)) for v, op, a, b in c["recipes"]}
            co = ordered(set(puzzle.starting_values), puzzle.targets, cg)
            self.assertIsNotNone(co, f"Candidate has cycle or missing dep: {c}")
            self.assertEqual(len(co), c["dag_nodes"])

    def test_d_bank_emission_diverse_equal_and_plus_one_and_runner_schema(self) -> None:
        # DAG where shared aux h1=24 has multiple equal-cost / +1 constructions from seeds {2,3,4,6,8,12}
        seeds = [2, 3, 4, 6, 8, 12]
        graph = {
            24: ("*", 4, 6),      # shared aux h1 (alternatives: 3*8, 2*12, 12+12, (6+6)*2, etc.)
            20: ("+", 8, 12),     # shared aux h2 (alternatives: 24-4, 4*5, (2+3)*4, etc.)
            48: ("*", 24, 2),     # target 1
            72: ("*", 24, 3),     # target 2
            60: ("*", 20, 3),     # target 3
            120: ("*", 20, 6),    # target 4
        }
        puzzle = Puzzle(
            id="practice_9999",
            starting_values=seeds,
            targets=[48, 72, 60, 120],
            value_limit=1_000_000,
            registers=48,
        )
        payload = serialize_d4_input(
            puzzle,
            graph,
            seconds=1.0,
            seed=11,
            delta=1,
            enable_d1_d3=False,
            enable_d4=True,
            enable_d4_multi=True,
            enable_plateau=True,
            max_emit=20,
            max_plateau=16,
        )
        cands, summary = _run_engine(self.binary, payload)
        sigs = {c["signature"] for c in cands}
        self.assertGreaterEqual(len(sigs), 2, f"Expected diverse bank DAGs, got {len(sigs)} ({summary})")
        self.assertTrue(
            any(c["dag_nodes"] in (summary["initial_dag_nodes"], summary["initial_dag_nodes"] + 1) for c in cands),
            "Expected equal-cost or +1 bank candidates",
        )
        for c in cands:
            self.assertLessEqual(c["dag_nodes"], summary["initial_dag_nodes"] + 1)
            cg = {int(v): (str(op), int(a), int(b)) for v, op, a, b in c["recipes"]}
            co = ordered(set(puzzle.starting_values), puzzle.targets, cg)
            self.assertIsNotNone(co)
            self.assertEqual(len(co), len(cg))

        # End-to-end test of run_d4.py runner on a temp mini-dataset
        prog_init = _compile_dag_naive(puzzle, graph)
        validate(puzzle, prog_init)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            p_csv = tmp_dir / "puzzles.csv"
            b_csv = tmp_dir / "baseline.csv"
            i_json = tmp_dir / "ids.json"
            out_dir = tmp_dir / "out"

            with p_csv.open("w", newline="") as f:
                w = csv.writer(f)
                w.writerow(("id", "starting_values", "targets", "value_limit", "registers"))
                w.writerow((puzzle.id, json.dumps(puzzle.starting_values), json.dumps(puzzle.targets), puzzle.value_limit, puzzle.registers))
            with b_csv.open("w", newline="") as f:
                w = csv.writer(f)
                w.writerow(("id", "program"))
                w.writerow((puzzle.id, json.dumps(prog_init)))
            i_json.write_text(json.dumps({"selected_ids": [puzzle.id]}))

            summary_out = run_dataset(
                dataset="practice",
                seconds=0.8,
                delta=1,
                out_dir=out_dir,
                workers=1,
                seed=42,
                puzzles_csv=p_csv,
                baseline_csv=b_csv,
                ids_json=i_json,
                binary_path=self.binary,
            )
            bank_file = out_dir / "practice_d4_bank.jsonl"
            improved_file = out_dir / "practice_d4_improved.csv"
            summary_file = out_dir / "practice_d4_summary.json"
            self.assertTrue(bank_file.exists())
            self.assertTrue(improved_file.exists())
            self.assertTrue(summary_file.exists())
            self.assertGreaterEqual(summary_out["total_bank_candidates"], 2)

            lines = [json.loads(l) for l in bank_file.read_text().splitlines() if l.strip()]
            for entry in lines:
                self.assertEqual(
                    set(entry.keys()),
                    {"puzzle_id", "candidate_id", "source", "dag_nodes", "dag_recipes"},
                )
                self.assertEqual(entry["puzzle_id"], puzzle.id)
                self.assertEqual(entry["source"], "d4_multi")
                cg = {int(v): (str(op), int(a), int(b)) for v, op, a, b in entry["dag_recipes"]}
                co = ordered(set(puzzle.starting_values), puzzle.targets, cg)
                self.assertIsNotNone(co)
                self.assertEqual(len(co), entry["dag_nodes"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

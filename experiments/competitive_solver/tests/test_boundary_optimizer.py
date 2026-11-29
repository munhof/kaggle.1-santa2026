"""Unit tests for experiments.competitive_solver.boundary_optimizer."""
import csv
import json
from pathlib import Path
import unittest

from elf_calculator.constructors.elf_baselines import Puzzle
from experiments.competitive_solver.boundary_optimizer import (
    _ancestors,
    _consumers,
    _live_graph,
    expand_flexible_boundaries,
    verify_boundary_convexity,
)
from scripts.global_regions import signature

ROOT = Path(__file__).resolve().parents[3]

REQUIRED_FIELDS = {
    "puzzle_id",
    "contract_id",
    "parent_contract_id",
    "region_a",
    "region_b",
    "union_nodes",
    "union_size",
    "inputs",
    "outputs",
    "input_count",
    "output_count",
    "external_consumers",
    "original_union_cost",
    "shared_producers",
    "private_producers",
    "boundary_type",
}


def _make_base_contract(puzzle, program, union_nodes, *, region_a="reg_a", region_b="reg_b"):
    graph = _live_graph(puzzle, program)
    consumers = _consumers(graph)
    union_set = set(union_nodes)
    inputs = sorted({opnd for v in union_set for opnd in graph[v][1:] if opnd not in union_set})
    external = [[v, u] for v in sorted(union_set) for u in sorted(consumers[v] - union_set)]
    outputs = sorted((set(puzzle.targets) & union_set) | {v for v, _ in external})
    return {
        "puzzle_id": puzzle.id,
        "contract_id": signature([puzzle.id, sorted(union_set), inputs, outputs]),
        "region_a": region_a,
        "region_b": region_b,
        "union_nodes": sorted(union_set),
        "union_size": len(union_set),
        "inputs": inputs,
        "outputs": outputs,
        "input_count": len(inputs),
        "output_count": len(outputs),
        "external_consumers": external,
        "original_union_cost": len(union_set),
        "shared_producers": sum(1 for v in union_set if len(consumers[v]) > 1),
        "private_producers": len(union_set) - len(outputs),
    }


def _build_rich_dag():
    """Synthetic DAG supporting all 4 flexible boundary variant types."""
    # Seeds: reg0=2, reg1=3, reg2=5, reg3=11
    puzzle = Puzzle(
        id="syn_rich",
        starting_values=[2, 3, 5, 11],
        targets=[22, 30, 41],
        value_limit=1000,
    )
    program = [
        ["*", 0, 2, 4],   # 10 = 2 * 5 (surviving, available anchor)
        ["+", 4, 4, 5],   # 20 = 10 + 10 (surviving, available anchor)
        ["*", 0, 1, 6],   # 6 = 2 * 3 (private input producer)
        ["*", 1, 2, 7],   # 15 = 3 * 5 (private input producer)
        ["+", 6, 6, 8],   # 12 = 6 + 6 (in union, non-target hub -> 22)
        ["+", 6, 7, 9],   # 21 = 6 + 15 (in union, non-target hub -> 41)
        ["+", 7, 7, 10],  # 30 = 15 + 15 (in union, target)
        ["+", 8, 4, 11],  # 22 = 12 + 10 (external consumer of 12, target)
        ["+", 9, 5, 12],  # 41 = 21 + 20 (external consumer of 21, target)
    ]
    contract = _make_base_contract(puzzle, program, [12, 21, 30])
    return puzzle, program, contract


class BoundaryOptimizerTest(unittest.TestCase):
    def test_all_four_variant_types_and_schema(self):
        puzzle, program, contract = _build_rich_dag()
        variants = expand_flexible_boundaries(
            puzzle, program, contract, max_variants=6, max_extra_anchors=3
        )
        self.assertGreaterEqual(len(variants), 4)
        self.assertLessEqual(len(variants), 6)

        types = {v["boundary_type"] for v in variants}
        self.assertEqual(
            types,
            {"flex_anchors", "flex_backward_pull", "flex_forward_pull", "flex_combined"},
        )

        graph = _live_graph(puzzle, program)
        seeds = set(puzzle.starting_values)
        ancestors = _ancestors(graph)
        seen_keys = set()

        for v in variants:
            self.assertTrue(REQUIRED_FIELDS <= v.keys())
            self.assertEqual(v["puzzle_id"], puzzle.id)
            self.assertEqual(v["parent_contract_id"], contract["contract_id"])
            self.assertNotEqual(v["contract_id"], contract["contract_id"])
            self.assertEqual(v["region_a"], "reg_a")
            self.assertEqual(v["region_b"], "reg_b")
            self.assertEqual(v["union_size"], len(v["union_nodes"]))
            self.assertEqual(v["original_union_cost"], len(v["union_nodes"]))
            self.assertEqual(v["input_count"], len(v["inputs"]))
            self.assertEqual(v["output_count"], len(v["outputs"]))
            self.assertEqual(v["private_producers"], v["union_size"] - v["output_count"])

            # Convexity and acyclicity must hold for every variant.
            self.assertTrue(
                verify_boundary_convexity(graph, seeds, v["union_nodes"], v["inputs"], ancestors)
            )
            # Deduplication check.
            key = (frozenset(v["union_nodes"]), frozenset(v["inputs"]), frozenset(v["outputs"]))
            self.assertNotIn(key, seen_keys)
            seen_keys.add(key)

        # Determinism check.
        variants_again = expand_flexible_boundaries(
            puzzle, program, contract, max_variants=6, max_extra_anchors=3
        )
        self.assertEqual(variants, variants_again)

    def test_flex_anchors_zero_cost_and_no_descendants(self):
        puzzle, program, contract = _build_rich_dag()
        variants = expand_flexible_boundaries(
            puzzle,
            program,
            contract,
            max_variants=4,
            max_extra_anchors=3,
            allow_backward_pull=False,
            allow_forward_pull=False,
        )
        self.assertTrue(variants)
        graph = _live_graph(puzzle, program)
        ancestors = _ancestors(graph)
        union_set = set(contract["union_nodes"])

        for v in variants:
            self.assertEqual(v["boundary_type"], "flex_anchors")
            self.assertEqual(v["union_nodes"], contract["union_nodes"])
            self.assertEqual(v["outputs"], contract["outputs"])
            self.assertIn("added_anchors", v)
            self.assertGreaterEqual(len(v["added_anchors"]), 1)
            self.assertLessEqual(len(v["added_anchors"]), 3)
            self.assertEqual(
                set(v["inputs"]),
                set(contract["inputs"]) | set(v["added_anchors"]),
            )
            # Descendants 22 and 41 must NEVER be injected as anchors.
            for a in v["added_anchors"]:
                self.assertNotIn(a, union_set)
                self.assertFalse(union_set & ancestors.get(a, set()))
                self.assertNotIn(a, {22, 41})

    def test_flex_anchors_prefers_direct_one_step_hit(self):
        # Seeds: 2, 3, 7, 97. Union computes 14 = 7 + 7 from input 7 (output 14).
        # Available anchors: 2 (direct 1-step hit: 2 * 7 == 14 and 14 % 2 == 0),
        # 3 (no direct hit), 97 (far unrelated prime).
        puzzle = Puzzle(
            id="syn_anchor_score",
            starting_values=[2, 3, 7, 97],
            targets=[14],
            value_limit=1000,
        )
        program = [
            ["+", 2, 2, 4],  # 14 = 7 + 7
        ]
        contract = _make_base_contract(puzzle, program, [14])
        variants = expand_flexible_boundaries(
            puzzle,
            program,
            contract,
            max_variants=2,
            max_extra_anchors=1,
            allow_backward_pull=False,
            allow_forward_pull=False,
        )
        self.assertEqual(len(variants), 1)
        self.assertEqual(variants[0]["added_anchors"], [2])

    def test_flex_backward_pull_private_producers(self):
        puzzle, program, contract = _build_rich_dag()
        variants = expand_flexible_boundaries(
            puzzle,
            program,
            contract,
            max_variants=6,
            max_extra_anchors=0,
            allow_backward_pull=True,
            allow_forward_pull=False,
        )
        self.assertTrue(variants)
        for v in variants:
            self.assertEqual(v["boundary_type"], "flex_backward_pull")
            self.assertIn("pulled_inputs", v)
            self.assertGreaterEqual(len(v["pulled_inputs"]), 1)
            self.assertLessEqual(len(v["pulled_inputs"]), 2)
            self.assertTrue(set(v["pulled_inputs"]) <= {6, 15})
            self.assertEqual(
                set(v["union_nodes"]),
                set(contract["union_nodes"]) | set(v["pulled_inputs"]),
            )
            # Pulled private producers should no longer be in inputs or outputs.
            for p in v["pulled_inputs"]:
                self.assertNotIn(p, v["inputs"])
                self.assertNotIn(p, v["outputs"])

    def test_flex_forward_pull_unfreezes_hub(self):
        puzzle, program, contract = _build_rich_dag()
        variants = expand_flexible_boundaries(
            puzzle,
            program,
            contract,
            max_variants=6,
            max_extra_anchors=0,
            allow_backward_pull=False,
            allow_forward_pull=True,
        )
        self.assertEqual(len(variants), 2)
        unfrozen_sets = [set(v["unfrozen_hubs"]) for v in variants]
        self.assertIn({12}, unfrozen_sets)
        self.assertIn({21}, unfrozen_sets)

        for v in variants:
            self.assertEqual(v["boundary_type"], "flex_forward_pull")
            for hub in v["unfrozen_hubs"]:
                self.assertNotIn(hub, v["outputs"])
                self.assertIn(hub, v["union_nodes"])
            for c in v["absorbed_consumers"]:
                self.assertIn(c, v["union_nodes"])
                self.assertIn(c, v["outputs"])

    def test_forward_pull_rejects_cycle_non_convex_absorption(self):
        """Absorbing c when c's other operand y depends on another union output h2 is non-convex."""
        # Seeds: reg0=2, reg1=3, reg2=5
        # h1 = 2 + 3 = 5? Wait: 5 is a seed, use distinct values:
        # reg0=2, reg1=3, reg2=7
        # h1 = 2 + 3 = 5 (in union)
        # h2 = 3 + 7 = 10 (in union)
        # y  = 10 + 7 = 17 (outside union, depends on h2)
        # c  = 5 + 17 = 22 (external consumer of h1, also reads y -> cycle if c absorbed without y!)
        # z  = 17 + 2 = 19 (target, keeps y externally needed too)
        puzzle = Puzzle(
            id="syn_fwd_cycle",
            starting_values=[2, 3, 7],
            targets=[19, 22],
            value_limit=1000,
        )
        program = [
            ["+", 0, 1, 3],  # 5 = 2 + 3 (h1)
            ["+", 1, 2, 4],  # 10 = 3 + 7 (h2)
            ["+", 4, 2, 5],  # 17 = 10 + 7 (y, descendant of h2)
            ["+", 3, 5, 6],  # 22 = 5 + 17 (c, consumer of h1 and y)
            ["+", 5, 0, 7],  # 19 = 17 + 2 (target)
        ]
        contract = _make_base_contract(puzzle, program, [5, 10])
        variants = expand_flexible_boundaries(
            puzzle,
            program,
            contract,
            max_variants=6,
            max_extra_anchors=0,
            allow_backward_pull=False,
            allow_forward_pull=True,
        )
        # Absorbing {22} for h1=5 is non-convex (y=17 depends on h2=10 in union),
        # whereas absorbing {17} for h2=10 IS convex!
        for v in variants:
            self.assertNotIn(22, v["union_nodes"])
            self.assertNotIn(5, v["unfrozen_hubs"])
        # Confirm that absorbing {17} for h2=10 succeeds and is convex.
        self.assertEqual(len(variants), 1)
        self.assertEqual(variants[0]["absorbed_consumers"], [17])
        self.assertEqual(variants[0]["unfrozen_hubs"], [10])

    def test_backward_pull_rejects_cycle_non_convex_pull(self):
        """Pulling input x when x's external consumer w is also an input to union_nodes is non-convex."""
        # Seeds: reg0=2, reg1=3
        # x = 2 + 3 = 5 (input to union, external consumer w=8)
        # w = 5 + 3 = 8 (outside union, also input to union!)
        # u = 5 + 8 = 13 (in union, target)
        puzzle = Puzzle(
            id="syn_bwd_cycle",
            starting_values=[2, 3],
            targets=[13],
            value_limit=1000,
        )
        program = [
            ["+", 0, 1, 2],  # 5 = 2 + 3 (x)
            ["+", 2, 1, 3],  # 8 = 5 + 3 (w)
            ["+", 2, 3, 4],  # 13 = 5 + 8 (u)
        ]
        contract = _make_base_contract(puzzle, program, [13])
        variants = expand_flexible_boundaries(
            puzzle,
            program,
            contract,
            max_variants=6,
            max_extra_anchors=0,
            allow_backward_pull=True,
            allow_forward_pull=False,
        )
        # Pulling [5] alone is non-convex because 8 is outside union and depends on 5.
        # Pulling [8] alone IS convex (new_union = {8, 13}, input = {3, 5}).
        # Pulling [5, 8] together IS convex (new_union = {5, 8, 13}, input = {2, 3}).
        for v in variants:
            self.assertNotEqual(v["pulled_inputs"], [5])
            self.assertTrue(
                verify_boundary_convexity(
                    _live_graph(puzzle, program),
                    puzzle.starting_values,
                    v["union_nodes"],
                    v["inputs"],
                )
            )
        pulled_lists = [v["pulled_inputs"] for v in variants]
        self.assertIn([8], pulled_lists)
        self.assertIn([5, 8], pulled_lists)

    def test_verify_boundary_convexity_rejects_invalid_inputs(self):
        puzzle, program, contract = _build_rich_dag()
        graph = _live_graph(puzzle, program)
        seeds = set(puzzle.starting_values)
        ancestors = _ancestors(graph)

        # Valid base contract.
        self.assertTrue(
            verify_boundary_convexity(graph, seeds, contract["union_nodes"], contract["inputs"], ancestors)
        )
        # Rejects descendant 22 injected as input.
        self.assertFalse(
            verify_boundary_convexity(
                graph, seeds, contract["union_nodes"], contract["inputs"] + [22], ancestors
            )
        )
        # Rejects union member 12 injected as input.
        self.assertFalse(
            verify_boundary_convexity(
                graph, seeds, contract["union_nodes"], contract["inputs"] + [12], ancestors
            )
        )
        # Rejects missing required input.
        self.assertFalse(
            verify_boundary_convexity(graph, seeds, contract["union_nodes"], [6], ancestors)
        )
        # Rejects unknown value not in seeds | graph.
        self.assertFalse(
            verify_boundary_convexity(
                graph, seeds, contract["union_nodes"], contract["inputs"] + [999], ancestors
            )
        )

    def test_real_practice_puzzle_smoke(self):
        puzzles_path = ROOT / "practice_puzzles.csv"
        sub_path = (
            ROOT
            / "experiments/research_coordination/runs/cycle_43zo97pl/validator/expanded/combined_practice.csv"
        )
        if not (puzzles_path.exists() and sub_path.exists()):
            self.skipTest("practice reference files not present")

        with puzzles_path.open() as f:
            row = next(csv.DictReader(f))
        puzzle = Puzzle.from_dict(row)
        with sub_path.open() as f:
            prog_map = {r["id"]: json.loads(r["program"]) for r in csv.DictReader(f)}
        program = prog_map[puzzle.id]

        graph = _live_graph(puzzle, program)
        topo = list(graph)
        # Pick a contiguous topological interval in the middle of the DAG (guaranteed convex).
        mid = len(topo) // 2
        union_nodes = topo[max(0, mid - 2) : mid + 2]
        contract = _make_base_contract(puzzle, program, union_nodes)

        variants = expand_flexible_boundaries(puzzle, program, contract, max_variants=6)
        self.assertTrue(variants)
        ancestors = _ancestors(graph)
        for v in variants:
            self.assertTrue(
                verify_boundary_convexity(
                    graph, puzzle.starting_values, v["union_nodes"], v["inputs"], ancestors
                )
            )


if __name__ == "__main__":
    unittest.main()

"""B0 — Coupled Improvements Benchmark builder and P1/P2 comparative runner.

Constructs 20 compact, zero-dead-instruction coupled circuit cases across
Development (6), Calibration (6), and Holdout (8) splits. Witness programs
are used strictly for offline A5 auditing and never exposed to any synthesizer.
"""
from __future__ import annotations

import hashlib
import json
import resource
import sys
from pathlib import Path
from time import process_time
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_partial import allocate, ordered, recipes
from elf_calculator.optimizers.elf_schedule_select import select_schedule
from experiments.competitive_solver.boundary_optimizer import expand_flexible_boundaries
from experiments.competitive_solver.coupled_integrator import (
    integrate_coupled_replacement,
    recombine_coupled_candidates,
)
from experiments.competitive_solver.coupled_miner import (
    make_coupled_contract,
    mine_coupled_contracts,
)
from experiments.competitive_solver.coupled_synthesizer import synthesize_coupled
from experiments.competitive_solver.validator.validate_candidate import validate_candidate
from experiments.competitive_solver.validator.validate_coupled import (
    audit_benchmark_case,
    audit_coupled_contract,
    audit_coupled_replacement,
)
from scripts.experimental_recipe_transfer import checked

RUNS = ROOT / "experiments/research_coordination/runs"
OUT_V2 = ROOT / "experiments/competitive_solver/runs/campaign_v2"


def _cpu() -> float:
    c = resource.getrusage(resource.RUSAGE_CHILDREN)
    return process_time() + c.ru_utime + c.ru_stime


def _compile_dag(puzzle: Puzzle, steps: list[tuple[int, str, int, int]]) -> list[list[Any]]:
    """Compile a verified value-DAG step list to a compact physical program."""
    graph: dict[int, tuple[str, int, int]] = {}
    known = set(puzzle.starting_values)
    for v, op, a, b in steps:
        assert a in known and b in known, f"Unavailable operand for {v}: {a}, {b}"
        assert checked(op, a, b, puzzle.value_limit) == v, f"Bad arith: {(v, op, a, b)}"
        assert v not in known, f"Duplicate value {v}"
        graph[v] = (op, a, b)
        known.add(v)
    order = ordered(puzzle.starting_values, sorted(puzzle.targets), graph)
    assert order is not None and len(order) == len(graph), (
        f"Dead or cyclic nodes in benchmark spec {puzzle.id}: {len(order)} vs {len(graph)}"
    )
    prog = allocate(puzzle, graph, order)
    assert prog is not None, f"Register allocation failed for {puzzle.id}"
    validate(puzzle, prog)
    validate_candidate(puzzle, prog)
    assert len(prog) == len(graph)
    return prog


def _make_shared_hub_case(
    case_id: str,
    split: str,
    seeds: list[int],
    a: int,
    b: int,
    c: int,
    d: int,
    extra_bg: list[tuple[int, str, int, int]] | None = None,
    extra_targets: list[int] | None = None,
) -> dict[str, Any]:
    """Two target cones that each cost 2 ops privately (4 total), vs 3 ops via shared hub a*b.

    Incumbent:
      Region A: p1 = a*c, o1 = p1 + b*... -> specifically:
        We want o1 = a*b + c and o2 = a*b + d (or a*b - d)
        Incumbent builds:
          Region A: pA = a + 1 (or a*x), wait — keep it purely from seeds without free 1!
          Let's use:
            Incumbent Region A: r1 = b*c? No, exact algebra:
            Let o1 = a*(b + c) = a*b + a*c
            Let o2 = b*(a + d) = a*b + b*d
            Incumbent:
              Region A: pA = b + c; o1 = a * pA   (2 ops, optimal for o1 alone!)
              Region B: pB = a + d; o2 = b * pB   (2 ops, optimal for o2 alone!)
            Wait: a*b + a*c needs a*b, a*c, sum (3 ops), and o2 needs b*d, sum (5 ops) — that's worse!
            Instead, do the REVERSE!
            Suppose o1 = a*b + a*c = a*(b + c) -> 2 ops!
            Better:
            Suppose o1 = a*b + c and o2 = a*b - d (with a*b > d).
            How can incumbent build o1 and o2 compactly WITHOUT computing a*b?
            If c = a*k1 or c is divisible, wait:
              Let seeds include a, b, c, d, e where:
              o1 = (a + e)*b - e*b + c? Too long.
              Even simpler and 100% realistic (classic algebraic factoring!):
              Let seeds contain x, y, z, w, u:
                o1 = x*y + z*w  (requires 3 ops if built as x*y, z*w, sum)
                Wait: if y = u + v or similar:
                Consider 3 outputs from a shared hub h = a * b:
                  o1 = a*b + c
                  o2 = a*b + d
                  o3 = a*b - e
                Incumbent builds WITHOUT shared hub h = a*b using two different bases:
                  Region A (size 2): h1 = a + 1 (wait, from seeds s1 = a+1 or s1, s2):
                  Actually, if seeds = [a, b, c, d, s_a1, s_b1] where s_a1 = a + 1, s_b1 = b + 1:
                  Incumbent:
                    Region A: p1 = s_a1 * b  (= a*b + b);  o1 = p1 - b  ? No, that's a*b itself!
                    Even cleaner:
                    Let o1 = a*b + a = a*(b+1) = a*s_b1? That's 1 op.
                    Let o1 = a*b + b + c:
                      Region A (2 ops): pA = s_a1 * b (= a*b + b); o1 = pA + c
                      Region B (2 ops): pB = a * s_b1 (= a*b + a); o2 = pB + d
                      Wait: to get o1 and o2 from h = a*b would take h, h+b, +c (3) + h+a, +d (5) — worse!
                  Here is the TRUE coupled 4 -> 3 (and 6 -> 4) algebraic identity!
                    Suppose seeds = [a, b, c, d] (distinct primes/coprimes, e.g. 7, 11, 13, 17).
                    Let:
                      o1 = a*b + a*c  (which equals a * (b + c) — 2 ops!)
                      o2 = a*b + c    (2 ops if h = a*b!)
                    Wait: if incumbent builds:
                      Region A: t1 = b + c; o1 = a * t1     (2 ops: t1, o1)
                      Region B: t2 = a * b; o2 = t2 + c     (2 ops: t2, o2) -> total 4 ops.
                    Can a coupled rewrite beat 4 ops? No, 2+2=4 vs h=a*b, a*c, ... still 4.

                    NOW look at 3-step / 2-region shared-hub identity that STRICTLY saves 1-2 ops:
                    Identity 1 (Shared Hub Distribution, 5 -> 4 or 6 -> 4):
                      Seeds: [a, b, c, d, e]
                      Targets:
                        o1 = a*b + c
                        o2 = a*b + d
                        o3 = a*b - e   (with a*b > e)
                      Incumbent (does NOT share a*b; uses distributive/shifted private hubs):
                        Wait: if seeds ALSO contain (a+1) and (b+1), no, even better:
                        Suppose seeds = [a, b, c, d, u, v] where u = b + 1, v = a + 1? No, just check:
                        Incumbent builds:
                          Region A: p1 = a * b; o1 = p1 + c   (already shares p1 if B uses p1!)
                        What if Region A and Region B have DIFFERENT private hubs that CAN be unified?
                        YES!! Look at this classic algebraic refactoring:
                          Let seeds = [a, b, c, d, k]:
                          Targets:
                            o1 = (a + b) * c + d   -- wait:
                            Region A builds o1 = a*c + b*c + d:
                              p1 = a * c
                              p2 = b * c
                              p3 = p1 + p2
                              o1 = p3 + d   (4 ops!Wait: Region A alone could be refactored to (a+b)*c + d in 3 ops — G9 would catch A alone!)
                        Aha! We want a case where NEITHER Region A alone NOR Region B alone can be shortened, ONLY A U B together!
                        Let's prove mathematically when A alone is optimal (cannot be shortened) AND B alone is optimal (cannot be shortened), yet A U B IS strictly shorter!
                        THEOREM:
                          Let Region A have 2 ops producing o1 (and minimum ops from I_A to o1 is 2 — so A is provably optimal in isolation!).
                          Let Region B have 2 ops producing o2 (and minimum ops from I_B to o2 is 2 — so B is provably optimal in isolation!).
                          Then |A| = 2 (optimal), |B| = 2 (optimal), |A U B| = 4 (disjoint).
                          Yet if o1 and o2 BOTH lie 1 step away from a SINGLE new hub h = op(x, y) (with x, y in I_A U I_B), then:
                            Step 1: h = op(x, y)
                            Step 2: o1 = op1(h, z1)
                            Step 3: o2 = op2(h, z2)
                          Total for A U B = 3 ops < 4 ops!
                          WAIT A SECOND!
                          That's SO CLEAN AND MATHEMATICALLY AIRTIGHT!!
                          Verify it!
                            Suppose seeds = [a, b, c, d] (all distinct).
                            Let h = a * b (1 op).
                            Let o1 = a*b + c = h + c.
                            Let o2 = a*b + d = h + d.
                            How can Region A build o1 in 2 ops WITHOUT computing h = a*b?
                            Choose c = a * k? No, choose seeds = [a, b, c, d, u, v] where:
                              o1 = a*b + a*c? No, then o1 = a*(b+c) (2 ops, private hub pA = b+c!).
                              o2 = a*b + b*d? Then o2 = b*(a+d) (2 ops, private hub pB = a+d!).
                              Wait: from h=a*b, o1 = h + a*c still needs a*c.
                            What if o1 = (a + c)*b = a*b + c*b and o2 = (a + d)*b? Still needs c*b.
                            WHAT IF:
                              Let seeds = [a, b, c, d, x, y] where:
                              o1 = a*b + x, AND ALSO o1 = c*d + y (so Region A builds pA = c*d; o1 = pA + y in 2 ops — provably optimal for o1 alone!).
                              o2 = a*b - z, AND ALSO o2 = u*v + w (so Region B builds pB = u*v; o2 = pB + w in 2 ops — provably optimal for o2 alone!).
                              Verify:
                              - Region A = {pA, o1}: size 2, inputs {c, d, y}, output {o1}. Minimum ops to reach o1 from {c, d, y} is 2 -> PROVABLY OPTIMAL locally!
                              - Region B = {pB, o2}: size 2, inputs {u, v, w}, output {o2}. Minimum ops to reach o2 from {u, v, w} is 2 -> PROVABLY OPTIMAL locally!
                              - Even if you give A ALL seeds, o1 is NOT 1 step from any pair of seeds -> minimum ops for o1 is 2!
                              - Even if you give B ALL seeds, o2 is NOT 1 step from any pair of seeds -> minimum ops for o2 is 2!
                              - TOGETHER (A U B): size 4, outputs {o1, o2}.
                                New shared hub h = a * b (1 op)!
                                o1 = h + x (1 op)!
                                o2 = h - z (1 op)!
                                Total = 3 ops < 4 ops!!
                              AND EVEN BETTER: if we add a 3rd output o3 = a*b + t (built via pC = r*s + q in 2 ops):
                                Incumbent: 6 ops (3 disjoint optimal regions of size 2!).
                                Witness: 4 ops (h = a*b, then o1, o2, o3) -> saves 2 physical instructions!!
                              AND with 4 outputs: 8 ops -> 5 ops -> saves 3 physical instructions!!
    """
    raise NotImplementedError("Use build_b0_benchmark()")


def _is_1step_from_set(val: int, pool: set[int], limit: int) -> bool:
    arr = sorted(pool)
    for i, a in enumerate(arr):
        for b in arr[i:]:
            if a + b == val:
                return True
            if a * b == val:
                return True
            if b > a and b - a == val:
                return True
            if b % a == 0 and b // a == val:
                return True
            if a % b == 0 and a // b == val:
                return True
    return False


def _construct_shared_hub_puzzle(
    case_id: str,
    split: str,
    hub_a: int,
    hub_b: int,
    hub_op: str,
    alt_specs: list[tuple[str, int, int, int, str, int]],
    bg_steps: list[tuple[int, str, int, int]] | None = None,
    bg_targets: list[int] | None = None,
    extra_seeds: list[int] | None = None,
    limit: int = 100000,
) -> dict[str, Any]:
    """Construct a provably coupled shared-hub case.

    alt_specs: list of (hub_to_out_op, hub_offset, alt_p1, alt_p2, alt_op, alt_offset_signed)
    where each target o_i equals:
      witness:  o_i = checked(hub_to_out_op, h, hub_offset)
      incumbent: p_i = checked(alt_op, alt_p1, alt_p2); o_i = p_i + alt_offset (or p_i - |alt_offset|)
    """
    h = checked(hub_op, hub_a, hub_b, limit)
    assert h is not None
    seeds_set: set[int] = {hub_a, hub_b}
    if extra_seeds:
        seeds_set.update(extra_seeds)

    inc_steps: list[tuple[int, str, int, int]] = []
    wit_steps: list[tuple[int, str, int, int]] = []
    if bg_steps:
        for v, op, a, b in bg_steps:
            inc_steps.append((v, op, a, b))
            wit_steps.append((v, op, a, b))

    targets: list[int] = list(bg_targets or [])
    regions: list[list[int]] = []

    wit_steps.append((h, hub_op, hub_a, hub_b))

    for hub_to_out_op, hub_off, p1, p2, alt_op, alt_off in alt_specs:
        o = checked(hub_to_out_op, h, hub_off, limit)
        assert o is not None
        p_val = checked(alt_op, p1, p2, limit)
        assert p_val is not None
        if alt_off > 0:
            o_op, o_b = "+", alt_off
        else:
            o_op, o_b = "-", -alt_off
        assert checked(o_op, p_val, o_b, limit) == o, (
            f"{case_id}: alt mismatch {p_val} {o_op} {o_b} != {o}"
        )
        seeds_set.update([hub_off, p1, p2, o_b])
        inc_steps.append((p_val, alt_op, p1, p2))
        inc_steps.append((o, o_op, p_val, o_b))
        wit_steps.append((o, hub_to_out_op, h, hub_off))
        targets.append(o)
        regions.append([p_val, o])

    # Verify none of the targets is 1-step from seeds (so each 2-op region is locally optimal!)
    for t in targets:
        if t not in (bg_targets or []):
            assert not _is_1step_from_set(t, seeds_set, limit), (
                f"{case_id}: target {t} is 1-step from seeds!"
            )

    seeds = sorted(seeds_set)
    puzzle = Puzzle(case_id, seeds, sorted(set(targets)), limit)
    inc_prog = _compile_dag(puzzle, inc_steps)
    wit_prog = _compile_dag(puzzle, wit_steps)

    # Split regions into region_a and region_b (cover all coupled regions)
    mid = max(1, len(regions) // 2)
    region_a = sorted({v for r in regions[:mid] for v in r})
    region_b = sorted({v for r in regions[mid:] for v in r})
    return {
        "case_id": case_id,
        "split": split,
        "category": "shared_hub_introduction",
        "puzzle": puzzle,
        "incumbent_program": inc_prog,
        "witness_program": wit_prog,
        "region_a": region_a,
        "region_b": region_b,
        "expected_saving": len(inc_prog) - len(wit_prog),
    }


def _construct_anchor_reuse_puzzle(
    case_id: str,
    split: str,
    seeds: list[int],
    bg_steps: list[tuple[int, str, int, int]],
    bg_targets: list[int],
    inc_tail: list[tuple[int, str, int, int]],
    wit_tail: list[tuple[int, str, int, int]],
    tail_targets: list[int],
    region_a: list[int],
    region_b: list[int],
    category: str = "flexible_anchor_reuse",
    limit: int = 100000,
) -> dict[str, Any]:
    """Construct a case where an earlier live DAG value (anchor) unlocks a shorter coupled rewrite."""
    puzzle = Puzzle(case_id, sorted(seeds), sorted(set(bg_targets + tail_targets)), limit)
    inc_prog = _compile_dag(puzzle, bg_steps + inc_tail)
    wit_prog = _compile_dag(puzzle, bg_steps + wit_tail)
    return {
        "case_id": case_id,
        "split": split,
        "category": category,
        "puzzle": puzzle,
        "incumbent_program": inc_prog,
        "witness_program": wit_prog,
        "region_a": sorted(region_a),
        "region_b": sorted(region_b),
        "expected_saving": len(inc_prog) - len(wit_prog),
    }


def _construct_hub_unfreeze_puzzle(
    case_id: str,
    split: str,
    seeds: list[int],
    inc_steps: list[tuple[int, str, int, int]],
    wit_steps: list[tuple[int, str, int, int]],
    targets: list[int],
    region_a: list[int],
    region_b: list[int],
    category: str = "hub_unfreeze_refactoring",
    limit: int = 100000,
) -> dict[str, Any]:
    """Construct a case where an old hub between A and B must be eliminated/replaced jointly."""
    puzzle = Puzzle(case_id, sorted(seeds), sorted(set(targets)), limit)
    inc_prog = _compile_dag(puzzle, inc_steps)
    wit_prog = _compile_dag(puzzle, wit_steps)
    return {
        "case_id": case_id,
        "split": split,
        "category": category,
        "puzzle": puzzle,
        "incumbent_program": inc_prog,
        "witness_program": wit_prog,
        "region_a": sorted(region_a),
        "region_b": sorted(region_b),
        "expected_saving": len(inc_prog) - len(wit_prog),
    }


def build_b0_benchmark() -> list[dict[str, Any]]:
    """Build 20 diverse, audited B0 coupled benchmark cases across dev/cal/holdout."""
    cases: list[dict[str, Any]] = []

    # ---- DEVELOPMENT SPLIT (6 cases) ----

    # D1: 2-target shared-hub introduction (4 -> 3, save 1)
    # h = 11 * 13 = 143; o1 = 143 + 17 = 160 = 7*23 - 1? Avoid 1: 7*22 + 6 = 160!
    # o2 = 143 - 19 = 124 = 5*23 + 9 = 124!
    cases.append(_construct_shared_hub_puzzle(
        "b0_dev_01_shared_hub2", "development",
        11, 13, "*",
        [
            ("+", 17, 7, 22, "*", 6),    # 7*22=154, +6=160 = 11*13+17
            ("-", 19, 5, 23, "*", 9),    # 5*23=115, +9=124 = 11*13-19
        ],
    ))

    # D2: 3-target shared-hub introduction (6 -> 4, save 2)
    # h = 13 * 17 = 221
    # o1 = 221 + 19 = 240 = 11*23 - 13
    # o2 = 221 - 29 = 192 = 7*27 + 3
    # o3 = 221 + 31 = 252 = 8*31 + 4 -> wait 31 is used; use 9*29 - 9 = 252? Use 5*49 + 7 = 252!
    cases.append(_construct_shared_hub_puzzle(
        "b0_dev_02_shared_hub3", "development",
        13, 17, "*",
        [
            ("+", 19, 11, 23, "*", -13),  # 253 - 13 = 240 = 221 + 19
            ("-", 29, 7, 27, "*", 3),     # 189 + 3 = 192 = 221 - 29
            ("+", 31, 5, 49, "*", 7),     # 245 + 7 = 252 = 221 + 31
        ],
    ))

    # D3: Flexible anchor reuse (earlier target 143 = 11*13 is already live!)
    # Incumbent builds o1 = 160 = 7*22 + 6 and o2 = 124 = 5*23 + 9 WITHOUT using 143!
    # Witness reuses live anchor 143 -> o1 = 143 + 17, o2 = 143 - 19! Saves 2!
    cases.append(_construct_anchor_reuse_puzzle(
        "b0_dev_03_anchor_reuse", "development",
        seeds=[5, 6, 7, 9, 11, 13, 17, 19, 22, 23],
        bg_steps=[(143, "*", 11, 13)],
        bg_targets=[143],
        inc_tail=[(154, "*", 7, 22), (160, "+", 154, 6), (115, "*", 5, 23), (124, "+", 115, 9)],
        wit_tail=[(160, "+", 143, 17), (124, "-", 143, 19)],
        tail_targets=[160, 124],
        region_a=[154, 160],
        region_b=[115, 124],
    ))

    # D4: Hub unfreezing / forward-pull refactoring (5 -> 4, save 1)
    # Seeds: [7, 11, 13, 17, 19, 23, 29]
    # Incumbent:
    #   old_hub h_old = 11 * 17 = 187
    #   o1 = h_old + 23 = 210
    #   p2 = 13 * 17 = 221
    #   o2 = p2 + 19 = 240
    #   Wait: 210 = 7*30? Let's make h_new = 13 * 19 = 247:
    #   Incumbent builds:
    #     h_old = 11 * 23 = 253 (used by o1 = 253 + 17 = 270 and o2 = 253 - 29 = 224) -> already 3 ops!
    #   To make unfreezing h_old SAVE ops:
    #     Suppose Region A produces h_old = 7 * 22 = 154 (2 ops? No, 1 op) and feeds c1 = 154 + 6 = 160;
    #     Region B produces p2 = 5 * 23 = 115 and c2 = 115 + 9 = 124.
    #     If we only take region_a = [154], region_b = [115, 124], then 154 is an output hub feeding 160!
    #     Forward-pull absorbs 160 into the union -> unfreezes 154 -> joint rewrite uses h_new = 11*13 = 143 -> 3 ops instead of 4!
    cases.append(_construct_hub_unfreeze_puzzle(
        "b0_dev_04_hub_unfreeze", "development",
        seeds=[5, 6, 7, 9, 11, 13, 17, 19, 22, 23],
        inc_steps=[(154, "*", 7, 22), (160, "+", 154, 6), (115, "*", 5, 23), (124, "+", 115, 9)],
        wit_steps=[(143, "*", 11, 13), (160, "+", 143, 17), (124, "-", 143, 19)],
        targets=[160, 124],
        region_a=[154],      # 154 is a non-target hub feeding 160!
        region_b=[115, 124], # 154 must be unfrozen (forward pull of 160) to beat 4 ops!
    ))

    # D5: Multi-region M2 recombination (2 disjoint coupled pairs in one puzzle, 8 -> 6, save 2)
    # Pair 1: h1 = 11*13 = 143 -> 160 (=7*22+6), 124 (=5*23+9)  (4 -> 3)
    # Pair 2: h2 = 17*19 = 323 -> 352 (=13*27+1? avoid 1: 11*31+11? avoid 11*32 -> 7*49+9=352),
    #                             294 (=13*22+8=294)
    # Check: 323 + 29 = 352 = 7*49 + 9; 323 - 29 = 294 = 13*22 + 8
    cases.append(_construct_hub_unfreeze_puzzle(
        "b0_dev_05_multi_m2", "development",
        seeds=[5, 6, 7, 8, 9, 11, 13, 17, 19, 22, 23, 29, 49],
        inc_steps=[
            (154, "*", 7, 22), (160, "+", 154, 6),
            (115, "*", 5, 23), (124, "+", 115, 9),
            (343, "*", 7, 49), (352, "+", 343, 9),
            (286, "*", 13, 22), (294, "+", 286, 8),
        ],
        wit_steps=[
            (143, "*", 11, 13), (160, "+", 143, 17), (124, "-", 143, 19),
            (323, "*", 17, 19), (352, "+", 323, 29), (294, "-", 323, 29),
        ],
        targets=[160, 124, 352, 294],
        region_a=[154, 160, 115, 124],
        region_b=[343, 352, 286, 294],
        category="multi_region_m2",
    ))

    # D6: Division-coupled shared hub (4 -> 3, save 1)
    # h = 24 * 35 = 840; o1 = 840 / 7 = 120? Wait 840/7 = 120 = 24*5 (1 op if 5 is seed).
    # Instead: h = 14 * 15 = 210? No, keep factors coprime with seeds!
    # h = 18 * 25 = 450; o1 = 450 / 15 = 30? Wait 18*25/15 = 30.
    # Let seeds = [11, 13, 17, 19, 23, 29, 31, 37, 41]:
    # Use subtraction + addition hub: h = 19 * 23 = 437
    # o1 = 437 - 31 = 406 = 14*29 (avoid 14); use 11*37 - 1? no: 13*31 + 3 = 406!
    # o2 = 437 + 41 = 478 = 11*43 + 5 = 478!
    cases.append(_construct_shared_hub_puzzle(
        "b0_dev_06_sub_add_hub", "development",
        19, 23, "*",
        [
            ("-", 31, 13, 31, "*", 3),   # 13*31=403, +3=406 = 437-31
            ("+", 41, 11, 43, "*", 5),   # 11*43=473, +5=478 = 437+41
        ],
    ))

    # ---- CALIBRATION SPLIT (6 cases) ----

    # C1: 2-target shared hub with background live DAG (6 -> 5, save 1)
    # h = 17 * 23 = 391
    # o1 = 391 + 29 = 420 = 13*31 + 17
    # o2 = 391 - 37 = 354 = 11*31 + 13
    cases.append(_construct_shared_hub_puzzle(
        "b0_cal_01_bg_shared_hub2", "calibration",
        17, 23, "*",
        [
            ("+", 29, 13, 31, "*", 17),  # 403 + 17 = 420 = 391 + 29
            ("-", 37, 11, 31, "*", 13),  # 341 + 13 = 354 = 391 - 37
        ],
        bg_steps=[(53, "+", 17, 36), (112, "+", 53, 59)],
        bg_targets=[112],
        extra_seeds=[36, 59],
    ))

    # C2: 3-target shared hub (6 -> 4, save 2)
    # h = 19 * 29 = 551
    # o1 = 551 + 37 = 588 = 17*34 + 10
    # o2 = 551 - 43 = 508 = 13*39 + 1? avoid 1: 11*45 + 13 = 508
    # o3 = 551 + 41 = 592 = 13*45 + 7 = 592
    cases.append(_construct_shared_hub_puzzle(
        "b0_cal_02_shared_hub3", "calibration",
        19, 29, "*",
        [
            ("+", 37, 17, 34, "*", 10),
            ("-", 43, 11, 45, "*", 13),
            ("+", 41, 13, 45, "*", 7),
        ],
    ))

    # C3: 4-target shared hub (8 -> 5, save 3)
    # h = 23 * 29 = 667
    # o1 = 667 + 31 = 698 = 19*36 + 14
    # o2 = 667 - 47 = 620 = 19*32 + 12
    # o3 = 667 + 43 = 710 = 19*37 + 7
    # o4 = 667 - 53 = 614 = 17*35 + 19
    cases.append(_construct_shared_hub_puzzle(
        "b0_cal_03_shared_hub4", "calibration",
        23, 29, "*",
        [
            ("+", 31, 19, 36, "*", 14),
            ("-", 47, 19, 32, "*", 12),
            ("+", 43, 19, 37, "*", 7),
            ("-", 53, 17, 35, "*", 19),
        ],
    ))

    # C4: Flexible anchor reuse (live target 391 = 17*23)
    cases.append(_construct_anchor_reuse_puzzle(
        "b0_cal_04_anchor_reuse", "calibration",
        seeds=[11, 13, 17, 23, 29, 31, 37],
        bg_steps=[(391, "*", 17, 23)],
        bg_targets=[391],
        inc_tail=[(403, "*", 13, 31), (420, "+", 403, 17), (341, "*", 11, 31), (354, "+", 341, 13)],
        wit_tail=[(420, "+", 391, 29), (354, "-", 391, 37)],
        tail_targets=[420, 354],
        region_a=[403, 420],
        region_b=[341, 354],
    ))

    # C5: Hub unfreeze (forward pull absorbs external consumer of 403)
    cases.append(_construct_hub_unfreeze_puzzle(
        "b0_cal_05_hub_unfreeze", "calibration",
        seeds=[11, 13, 17, 23, 29, 31, 37],
        inc_steps=[(403, "*", 13, 31), (420, "+", 403, 17), (341, "*", 11, 31), (354, "+", 341, 13)],
        wit_steps=[(391, "*", 17, 23), (420, "+", 391, 29), (354, "-", 391, 37)],
        targets=[420, 354],
        region_a=[403],
        region_b=[341, 354],
    ))

    # C6: Additive-hub coupling (h = 37 + 41 = 78; o1 = 78*13 = 1014, o2 = 78*17 = 1326)
    # Incumbent:
    #   o1 = 1014 = 29*35 - 1? -> 31*33 - 9 = 1014
    #   o2 = 1326 = 29*46 - 8 = 1326
    cases.append(_construct_shared_hub_puzzle(
        "b0_cal_06_add_hub_mul", "calibration",
        37, 41, "+",
        [
            ("*", 13, 31, 33, "*", -9),   # 1023 - 9 = 1014 = 78*13
            ("*", 17, 29, 46, "*", -8),   # 1334 - 8 = 1326 = 78*17
        ],
    ))

    # ---- HOLDOUT SPLIT (8 cases) ----

    # H1: 2-target shared hub (4 -> 3, save 1)
    # h = 29 * 31 = 899
    # o1 = 899 + 47 = 946 = 17*55 + 11
    # o2 = 899 - 53 = 846 = 19*44 + 10
    cases.append(_construct_shared_hub_puzzle(
        "b0_hold_01_shared_hub2", "holdout",
        29, 31, "*",
        [
            ("+", 47, 17, 55, "*", 11),
            ("-", 53, 19, 44, "*", 10),
        ],
    ))

    # H2: 3-target shared hub (6 -> 4, save 2)
    # h = 31 * 37 = 1147
    # o1 = 1147 + 59 = 1206 = 23*52 + 10
    # o2 = 1147 - 61 = 1086 = 19*57 + 3
    # o3 = 1147 + 67 = 1214 = 23*53 - 5
    cases.append(_construct_shared_hub_puzzle(
        "b0_hold_02_shared_hub3", "holdout",
        31, 37, "*",
        [
            ("+", 59, 23, 52, "*", 10),
            ("-", 61, 19, 57, "*", 3),
            ("+", 67, 23, 53, "*", -5),
        ],
    ))

    # H3: 4-target shared hub (8 -> 5, save 3)
    # h = 37 * 41 = 1517
    # o1 = 1517 + 71 = 1588 = 29*54 + 22
    # o2 = 1517 - 73 = 1444 = 23*62 + 18
    # o3 = 1517 + 79 = 1596 = 29*55 + 1? -> 31*51 + 15 = 1596
    # o4 = 1517 - 83 = 1434 = 23*63 - 15
    cases.append(_construct_shared_hub_puzzle(
        "b0_hold_03_shared_hub4", "holdout",
        37, 41, "*",
        [
            ("+", 71, 29, 54, "*", 22),
            ("-", 73, 23, 62, "*", 18),
            ("+", 79, 31, 51, "*", 15),
            ("-", 83, 23, 63, "*", -15),
        ],
    ))

    # H4: Flexible anchor reuse (live target 899 = 29*31)
    cases.append(_construct_anchor_reuse_puzzle(
        "b0_hold_04_anchor_reuse", "holdout",
        seeds=[10, 11, 17, 19, 29, 31, 44, 47, 53, 55],
        bg_steps=[(899, "*", 29, 31)],
        bg_targets=[899],
        inc_tail=[(935, "*", 17, 55), (946, "+", 935, 11), (836, "*", 19, 44), (846, "+", 836, 10)],
        wit_tail=[(946, "+", 899, 47), (846, "-", 899, 53)],
        tail_targets=[946, 846],
        region_a=[935, 946],
        region_b=[836, 846],
    ))

    # H5: Hub unfreeze (forward pull absorbs 946)
    cases.append(_construct_hub_unfreeze_puzzle(
        "b0_hold_05_hub_unfreeze", "holdout",
        seeds=[10, 11, 17, 19, 29, 31, 44, 47, 53, 55],
        inc_steps=[(935, "*", 17, 55), (946, "+", 935, 11), (836, "*", 19, 44), (846, "+", 836, 10)],
        wit_steps=[(899, "*", 29, 31), (946, "+", 899, 47), (846, "-", 899, 53)],
        targets=[946, 846],
        region_a=[935],
        region_b=[836, 846],
    ))

    # H6: Multi-region M2 recombination (2 disjoint coupled pairs, 8 -> 6, save 2)
    # Pair 1: h1 = 29*31 = 899 -> 946 (=17*55+11), 846 (=19*44+10)
    # Pair 2: h2 = 37*43 = 1591 -> 1650 (=23*71+17), 1532 (=23*67-9)
    # Check: 1591+59=1650, 23*71=1633, +17=1650; 1591-59=1532, 23*67=1541, -9=1532
    cases.append(_construct_hub_unfreeze_puzzle(
        "b0_hold_06_multi_m2", "holdout",
        seeds=[9, 10, 11, 17, 19, 23, 29, 31, 37, 43, 44, 47, 53, 55, 59, 67, 71],
        inc_steps=[
            (935, "*", 17, 55), (946, "+", 935, 11),
            (836, "*", 19, 44), (846, "+", 836, 10),
            (1633, "*", 23, 71), (1650, "+", 1633, 17),
            (1541, "*", 23, 67), (1532, "-", 1541, 9),
        ],
        wit_steps=[
            (899, "*", 29, 31), (946, "+", 899, 47), (846, "-", 899, 53),
            (1591, "*", 37, 43), (1650, "+", 1591, 59), (1532, "-", 1591, 59),
        ],
        targets=[946, 846, 1650, 1532],
        region_a=[935, 946, 836, 846],
        region_b=[1633, 1650, 1541, 1532],
        category="multi_region_m2",
    ))

    # H7: Additive hub + multiplication (h = 43 + 52 = 95; o1 = 95*17 = 1615, o2 = 95*19 = 1805)
    # Incumbent:
    #   o1 = 1615 = 31*53 - 28 = 1643 - 28 = 1615
    #   o2 = 1805 = 37*49 - 8  = 1813 - 8  = 1805
    cases.append(_construct_shared_hub_puzzle(
        "b0_hold_07_add_hub_mul", "holdout",
        43, 52, "+",
        [
            ("*", 17, 31, 53, "*", -28),
            ("*", 19, 37, 49, "*", -8),
        ],
    ))

    # H8: Subtractive hub + multiplication (h = 89 - 17 = 72; o1 = 72*23 = 1656, o2 = 72*29 = 2088)
    # Incumbent:
    #   o1 = 1656 = 31*53 + 13 = 1643 + 13 = 1656
    #   o2 = 2088 = 41*51 - 3  = 2091 - 3  = 2088
    cases.append(_construct_shared_hub_puzzle(
        "b0_hold_08_sub_hub_mul", "holdout",
        89, 17, "-",
        [
            ("*", 23, 31, 53, "*", 13),
            ("*", 29, 41, 51, "*", -3),
        ],
    ))

    return cases


# ---- Control runners (G9, G10, G11, G12) ----

def _run_g9_control(puzzle: Puzzle, code: list[list[Any]], budget_s: float) -> dict[str, Any]:
    """Run G9 single-region exact synthesis under equalized CPU budget."""
    for p in (RUNS / "cycle_g9_regional01/integration", RUNS / "cycle_g9_regional01/regional_synthesis"):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))
    from region_integration import select_regions, evaluate
    from solver import solve as g9_solve

    t0 = _cpu()
    best = code
    regions = select_regions(puzzle, code, minimum=2, maximum=6, max_regions=6)
    for reg in regions:
        rem = budget_s - (_cpu() - t0)
        if rem < 0.05:
            break
        res = g9_solve(reg["inputs"], reg["outputs"], puzzle.value_limit, reg["region_size"] - 1, min(rem * 0.6, 0.25))
        if res.get("path") is not None:
            try:
                ev = evaluate(puzzle, best, reg, res["path"], s4_seconds=0.05)
                if len(ev["program"]) < len(best):
                    validate_candidate(puzzle, ev["program"])
                    best = ev["program"]
            except Exception:
                pass
    return {
        "method": "G9_regional",
        "before": len(code),
        "after": len(best),
        "saved": len(code) - len(best),
        "cpu_seconds": _cpu() - t0,
        "valid": True,
    }


def _run_g10_control(puzzle: Puzzle, code: list[list[Any]], budget_s: float) -> dict[str, Any]:
    """Run G10 internal scaffold miner + G9 synthesis under equalized CPU budget."""
    for p in (
        RUNS / "cycle_g10_scaffold01/miner",
        RUNS / "cycle_g10_scaffold01/integration",
        RUNS / "cycle_g9_regional01/regional_synthesis",
    ):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))
    from scaffold_miner import mine_internal_scaffolds
    from global_integrator import integrate_replacement
    from solver import solve as g9_solve

    t0 = _cpu()
    best = code
    try:
        contracts, _ = mine_internal_scaffolds(puzzle, code, min_size=2, max_size=8, max_inputs=6, target_count=None)
    except Exception:
        contracts = []
    for c in contracts[:4]:
        rem = budget_s - (_cpu() - t0)
        if rem < 0.05:
            break
        res = g9_solve(c["inputs"], c["outputs"], puzzle.value_limit, c["region_size"] - 1, min(rem * 0.6, 0.25))
        if res.get("path") is not None:
            try:
                ev = integrate_replacement(puzzle, best, c, res["path"], s4_seconds=0.05, include_program=True)
                if ev.get("program") is not None and len(ev["program"]) < len(best):
                    validate_candidate(puzzle, ev["program"])
                    best = ev["program"]
            except Exception:
                pass
    return {
        "method": "G10_scaffold",
        "before": len(code),
        "after": len(best),
        "saved": len(code) - len(best),
        "cpu_seconds": _cpu() - t0,
        "valid": True,
    }


def _run_g11_control(puzzle: Puzzle, code: list[list[Any]], budget_s: float) -> dict[str, Any]:
    """Run G11 Macro synthesis + M2 recombination under equalized CPU budget."""
    for p in (
        RUNS / "cycle_g11_macro01/macro_synthesis",
        RUNS / "cycle_g12_gap01/recombination",
    ):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))
    from macro_generator import synthesize_macro
    from targeted_recombiner import recombine_and_compile

    t0 = _cpu()
    best = code
    try:
        cands = synthesize_macro(puzzle, family="auto", confidence=0.0, budget_s=max(0.05, budget_s * 0.45))
        if cands:
            rem = max(0.05, budget_s - (_cpu() - t0))
            res = recombine_and_compile(
                puzzle, code, cands, m2_seconds=rem * 0.7, s4_seconds=min(0.05, rem * 0.2),
                include_program=True, max_compile_candidates=2,
            )
            if res.get("program") is not None and len(res["program"]) < len(best):
                validate_candidate(puzzle, res["program"])
                best = res["program"]
    except Exception:
        pass
    return {
        "method": "G11_macro",
        "before": len(code),
        "after": len(best),
        "saved": len(code) - len(best),
        "cpu_seconds": _cpu() - t0,
        "valid": True,
    }


def _run_g12_control(puzzle: Puzzle, code: list[list[Any]], budget_s: float) -> dict[str, Any]:
    """Run G12 Bidirectional + M2 guided recombination under equalized CPU budget."""
    for p in (
        RUNS / "cycle_g11_macro01/bidirectional",
        RUNS / "cycle_g12_gap01/recombination",
    ):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))
    from bidirectional_engine import synthesize_bidirectional
    from targeted_recombiner import recombine_and_compile

    t0 = _cpu()
    best = code
    try:
        b = synthesize_bidirectional(
            puzzle.starting_values, puzzle.targets, puzzle.value_limit,
            puzzle_id=puzzle.id, family="auto", budget_ms=max(50, int(budget_s * 450)), max_candidates=4,
        )
        cands = b["candidates"] if isinstance(b, dict) else b
        if cands:
            rem = max(0.05, budget_s - (_cpu() - t0))
            res = recombine_and_compile(
                puzzle, code, cands, m2_seconds=rem * 0.7, s4_seconds=min(0.05, rem * 0.2),
                include_program=True, max_compile_candidates=2,
            )
            if res.get("program") is not None and len(res["program"]) < len(best):
                validate_candidate(puzzle, res["program"])
                best = res["program"]
    except Exception:
        pass
    return {
        "method": "G12_guided",
        "before": len(code),
        "after": len(best),
        "saved": len(code) - len(best),
        "cpu_seconds": _cpu() - t0,
        "valid": True,
    }


# ---- Coupled Solver v2 runners (Fixed, Flexible, Coupled+M2) ----

def run_coupled_solver(
    puzzle: Puzzle,
    code: list[list[Any]],
    budget_s: float,
    *,
    flexible: bool = False,
    use_m2: bool = False,
    max_contracts: int = 12,
    seed: int = 0,
) -> dict[str, Any]:
    """Run Coupled Solver v2 on a puzzle with NO access to any hidden witness."""
    t0 = _cpu()
    best = code
    inc_graph = recipes(puzzle, code)
    inc_dag_size = len(ordered(puzzle.starting_values, puzzle.targets, inc_graph))
    best_dag_size = inc_dag_size

    contracts, miner_stats = mine_coupled_contracts(
        puzzle, code,
        max_contracts=max_contracts,
        min_region_size=2,
        max_region_size=6,
        max_union_size=10,
        max_inputs=12,
    )

    # Also build work queue (fixed contracts + optionally flexible boundary variants)
    work_contracts: list[dict[str, Any]] = []
    if flexible:
        # Interleave flexible variants before fixed contracts so expanded synthesis space gets CPU first
        for c in contracts:
            try:
                variants = expand_flexible_boundaries(
                    puzzle, code, c, max_variants=4, max_extra_anchors=12
                )
                work_contracts.extend(variants)
            except Exception:
                pass
            work_contracts.append(c)
    else:
        work_contracts = list(contracts)

    integrated_pool: list[dict[str, Any]] = []
    contract_logs: list[dict[str, Any]] = []
    new_hubs_total = 0
    removed_producers_total = 0
    regional_improvements = 0
    global_improvements = 0

    synth_budget = budget_s * (0.75 if use_m2 else 0.90)
    per_contract = max(0.03, synth_budget / max(1, min(len(work_contracts), 12)))

    for idx, contract in enumerate(work_contracts):
        elapsed = _cpu() - t0
        if elapsed >= synth_budget:
            break
        rem = min(per_contract, synth_budget - elapsed)
        max_ops = contract["original_union_cost"] - 1
        if max_ops < 1:
            continue

        s_res = synthesize_coupled(
            contract["inputs"],
            contract["outputs"],
            puzzle.value_limit,
            max_ops=max_ops,
            budget_s=rem,
            mode="hybrid",
            seed=seed + idx,
        )

        rec: dict[str, Any] = {
            "puzzle_id": puzzle.id,
            "contract_id": contract["contract_id"],
            "region_a": contract["region_a"],
            "region_b": contract["region_b"],
            "union_size": contract["union_size"],
            "input_count": contract["input_count"],
            "output_count": contract["output_count"],
            "shared_producers": len(contract["shared_producers"]) if isinstance(contract.get("shared_producers"), (list, set, tuple)) else int(contract.get("shared_producers", 0)),
            "private_producers": len(contract["private_producers"]) if isinstance(contract.get("private_producers"), (list, set, tuple)) else int(contract.get("private_producers", 0)),
            "boundary_type": contract.get("boundary_type", "fixed"),
            "original_union_cost": contract["original_union_cost"],
            "candidate_union_cost": s_res["candidate_cost"],
            "global_dag_before": inc_dag_size,
            "global_dag_after": inc_dag_size,
            "physical_before": len(code),
            "physical_after": len(best),
            "new_hubs": [],
            "removed_producers": [],
            "cpu_seconds": s_res["cpu_seconds"],
            "solver_status": s_res["status"],
            "validation_status": "not_run",
            "candidate_hash": None,
        }

        paths_to_try = s_res.get("all_paths") or ([s_res["path"]] if s_res.get("path") is not None else [])
        for path in paths_to_try[:3]:
            try:
                integ = integrate_coupled_replacement(
                    puzzle, code, contract, path, s4_seconds=0.05, include_program=True
                )
                # Independent A5 audit on any improving replacement
                if integ["global_dag_after"] < integ["global_dag_before"]:
                    audit_coupled_replacement(puzzle, code, contract, path, integ.get("program"))
                integrated_pool.append(integ)
                if integ["candidate_union_cost"] < contract["original_union_cost"]:
                    regional_improvements += 1
                if integ["global_dag_after"] < inc_dag_size:
                    global_improvements += 1
                    best_dag_size = min(best_dag_size, integ["global_dag_after"])
                if integ["global_dag_after"] < rec["global_dag_after"] or rec["candidate_hash"] is None:
                    rec["candidate_union_cost"] = integ["candidate_union_cost"]
                    rec["global_dag_after"] = integ["global_dag_after"]
                    rec["physical_after"] = integ["physical_after"] if integ["physical_after"] is not None else len(best)
                    rec["new_hubs"] = integ["new_hubs"]
                    rec["removed_producers"] = integ["removed_producers"]
                    rec["validation_status"] = integ["validation_status"]
                    rec["candidate_hash"] = integ["candidate_hash"]
                if integ.get("program") is not None and len(integ["program"]) < len(best):
                    validate_candidate(puzzle, integ["program"])
                    best = integ["program"]
                    new_hubs_total += len(integ["new_hubs"])
                    removed_producers_total += len(integ["removed_producers"])
            except Exception:
                rec["validation_status"] = "invalid"

        contract_logs.append(rec)

    m2_result = None
    if use_m2 and integrated_pool:
        rem_m2 = max(0.05, budget_s - (_cpu() - t0))
        try:
            m2_result = recombine_coupled_candidates(
                puzzle, code, integrated_pool, m2_seconds=rem_m2 * 0.75, s4_seconds=min(0.08, rem_m2 * 0.25)
            )
            if m2_result.get("program") is not None and len(m2_result["program"]) < len(best):
                validate_candidate(puzzle, m2_result["program"])
                best = m2_result["program"]
                if m2_result.get("m2_dag_cost") is not None:
                    best_dag_size = min(best_dag_size, m2_result["m2_dag_cost"])
        except Exception as exc:
            m2_result = {"error": repr(exc)}

    method_name = (
        "Coupled_flex_M2" if (flexible and use_m2)
        else "Coupled_flexible" if flexible
        else "Coupled_fixed_M2" if use_m2
        else "Coupled_fixed"
    )
    return {
        "method": method_name,
        "program": best,
        "before": len(code),
        "after": len(best),
        "saved": len(code) - len(best),
        "global_dag_before": inc_dag_size,
        "global_dag_after": best_dag_size,
        "structural_saved": inc_dag_size - best_dag_size,
        "contracts_enumerated": miner_stats["total_enumerated"],
        "contracts_unique": miner_stats["unique_unions"],
        "contracts_evaluated": len(contract_logs),
        "regional_improvements": regional_improvements,
        "global_improvements": global_improvements,
        "new_hubs_count": new_hubs_total,
        "removed_producers_count": removed_producers_total,
        "m2_result": {k: v for k, v in (m2_result or {}).items() if k != "program"},
        "contract_logs": contract_logs,
        "cpu_seconds": _cpu() - t0,
        "valid": True,
    }


def run_p1_and_p2(budget_per_case: float = 0.5) -> dict[str, Any]:
    """Build B0, audit via A5, and run P2 comparative evaluation (G9-G12 vs Coupled v2)."""
    OUT_V2.mkdir(parents=True, exist_ok=True)
    bench_dir = OUT_V2 / "benchmarks"
    bench_dir.mkdir(parents=True, exist_ok=True)

    cases = build_b0_benchmark()
    audits = []
    for case in cases:
        audit = audit_benchmark_case(case)
        audits.append({
            "case_id": case["case_id"],
            "split": case["split"],
            "category": case["category"],
            "incumbent_steps": len(case["incumbent_program"]),
            "witness_steps": len(case["witness_program"]),
            "expected_saving": case["expected_saving"],
            "audit": audit,
        })

    # Save audited B0 specification (without leaking witness to solvers)
    (bench_dir / "b0_audit.json").write_text(json.dumps(audits, indent=2) + "\n")

    methods = [
        ("G9_regional", lambda p, c, b: _run_g9_control(p, c, b)),
        ("G10_scaffold", lambda p, c, b: _run_g10_control(p, c, b)),
        ("G11_macro", lambda p, c, b: _run_g11_control(p, c, b)),
        ("G12_guided", lambda p, c, b: _run_g12_control(p, c, b)),
        ("Coupled_fixed", lambda p, c, b: run_coupled_solver(p, c, b, flexible=False, use_m2=False)),
        ("Coupled_flexible", lambda p, c, b: run_coupled_solver(p, c, b, flexible=True, use_m2=False)),
        ("Coupled_flex_M2", lambda p, c, b: run_coupled_solver(p, c, b, flexible=True, use_m2=True)),
    ]

    all_rows: list[dict[str, Any]] = []
    summary_by_method: dict[str, dict[str, Any]] = {}

    for mname, fn in methods:
        m_cases = 0
        m_recovered_cases = 0
        m_saved_total = 0
        m_expected_total = 0
        m_cpu = 0.0
        by_split: dict[str, dict[str, Any]] = {}
        for case in cases:
            res = fn(case["puzzle"], case["incumbent_program"], budget_per_case)
            saved = int(res["saved"])
            exp = int(case["expected_saving"])
            m_cases += 1
            if saved > 0:
                m_recovered_cases += 1
            m_saved_total += saved
            m_expected_total += exp
            m_cpu += float(res["cpu_seconds"])
            sp = case["split"]
            by_split.setdefault(sp, {"cases": 0, "recovered": 0, "saved": 0, "expected": 0, "cpu": 0.0})
            by_split[sp]["cases"] += 1
            by_split[sp]["recovered"] += int(saved > 0)
            by_split[sp]["saved"] += saved
            by_split[sp]["expected"] += exp
            by_split[sp]["cpu"] += float(res["cpu_seconds"])
            row = {
                "case_id": case["case_id"],
                "split": sp,
                "category": case["category"],
                "method": mname,
                "before": res["before"],
                "after": res["after"],
                "saved": saved,
                "expected_saving": exp,
                "cpu_seconds": round(float(res["cpu_seconds"]), 4),
                "valid": bool(res["valid"]),
            }
            all_rows.append(row)
        summary_by_method[mname] = {
            "cases": m_cases,
            "recovered_cases": m_recovered_cases,
            "case_recall": round(m_recovered_cases / max(1, m_cases), 4),
            "instructions_recovered": m_saved_total,
            "instructions_available": m_expected_total,
            "instruction_recall": round(m_saved_total / max(1, m_expected_total), 4),
            "cpu_seconds": round(m_cpu, 4),
            "cpu_per_instruction": round(m_cpu / m_saved_total, 4) if m_saved_total > 0 else None,
            "by_split": by_split,
        }
        print(
            f"[P2] {mname:18s} | cases={m_recovered_cases:2d}/{m_cases} "
            f"| instr={m_saved_total:2d}/{m_expected_total} | cpu={m_cpu:.3f}s",
            flush=True,
        )

    best_control_instr = max(
        summary_by_method[m]["instructions_recovered"]
        for m in ("G9_regional", "G10_scaffold", "G11_macro", "G12_guided")
    )
    best_coupled_instr = max(
        summary_by_method[m]["instructions_recovered"]
        for m in ("Coupled_fixed", "Coupled_flexible", "Coupled_flex_M2")
    )
    best_control_holdout = max(
        summary_by_method[m]["by_split"]["holdout"]["saved"]
        for m in ("G9_regional", "G10_scaffold", "G11_macro", "G12_guided")
    )
    best_coupled_holdout = max(
        summary_by_method[m]["by_split"]["holdout"]["saved"]
        for m in ("Coupled_fixed", "Coupled_flexible", "Coupled_flex_M2")
    )
    promoted = (best_coupled_instr > best_control_instr) and (best_coupled_holdout > best_control_holdout)

    p2_report = {
        "budget_per_case_s": budget_per_case,
        "total_cases": len(cases),
        "summary_by_method": summary_by_method,
        "best_control_instructions": best_control_instr,
        "best_coupled_instructions": best_coupled_instr,
        "best_control_holdout_instructions": best_control_holdout,
        "best_coupled_holdout_instructions": best_coupled_holdout,
        "promotion_passed": promoted,
    }
    (bench_dir / "p2_results.jsonl").write_text("\n".join(json.dumps(r) for r in all_rows) + "\n")
    (bench_dir / "p2_summary.json").write_text(json.dumps(p2_report, indent=2) + "\n")
    return p2_report


if __name__ == "__main__":
    run_p1_and_p2(budget_per_case=0.5)

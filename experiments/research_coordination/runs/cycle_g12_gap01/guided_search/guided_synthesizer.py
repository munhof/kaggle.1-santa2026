"""Incumbent-Guided Cost-Bounded Macro & Bidirectional Search Orchestrator (G12 — Subagent A3).

Uses the incumbent DAG as a cost bound & marginal-cost oracle (without forcing its
structure as a fixed template) to synthesize complete, valid global DAGs with
near-zero or negative structural gap (Delta_D = D_cand - D_inc <= +10, ideally -2..+3)
while discovering genuinely new shared hubs & multi-target algebraic paths.

Supports 4 clean ablation modes for E2 / E3 / E4:
  - unguided        : G11 A2 (macro_generator) + G11 A3 (bidirectional_engine) ab initio only
  - cost_guided     : Incumbent-cost-bounded large-block re-synthesis via guided_mitm (cost only)
  - reuse_guided    : Hub-unsharing & multi-target shared-hub blocks + reuse/private scoring
  - combined_guided : Cost-bounded B&B + reuse/private scoring + multi-block restarts + G11 global
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

# Ensure repository root is importable regardless of invocation CWD
_THIS_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _THIS_DIR.parents[4]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from elf_calculator.constructors.elf_baselines import Puzzle
from elf_calculator.optimizers.elf_partial import ordered, recipes
from scripts.experimental_recipe_transfer import checked
from scripts.global_regions import signature

# Reuse G11 A2 (macro_generator) and G11 A3 (bidirectional_engine)
from experiments.research_coordination.runs.cycle_g11_macro01.macro_synthesis.macro_generator import (
    synthesize_macro,
)
from experiments.research_coordination.runs.cycle_g11_macro01.bidirectional.bidirectional_engine import (
    synthesize_bidirectional,
)

BINARY_PATH = _THIS_DIR / "guided_mitm"
SOURCE_PATH = _THIS_DIR / "guided_mitm.cpp"

VALID_MODES = ("unguided", "cost_guided", "reuse_guided", "combined_guided")


# ---------------------------------------------------------------------------
# Binary management & C++ guided_mitm invocation
# ---------------------------------------------------------------------------

def ensure_guided_mitm_binary(binary_path: Path = BINARY_PATH) -> Path:
    """Compile guided_mitm.cpp with C++20 -O3 -march=native -Wall -Wextra if needed."""
    if binary_path.exists() and os.access(binary_path, os.X_OK):
        if SOURCE_PATH.exists() and binary_path.stat().st_mtime >= SOURCE_PATH.stat().st_mtime:
            return binary_path
    if not SOURCE_PATH.exists():
        raise FileNotFoundError(f"Missing C++ source: {SOURCE_PATH}")
    cmd = [
        "g++",
        "-std=c++20",
        "-O3",
        "-march=native",
        "-Wall",
        "-Wextra",
        "-o",
        str(binary_path),
        str(SOURCE_PATH),
    ]
    subprocess.run(cmd, check=True)
    return binary_path


def run_guided_mitm(
    starting_values: Sequence[int],
    targets: Sequence[int],
    value_limit: int,
    *,
    cost_bound: int,
    margin: int = 4,
    budget_ms: int = 150,
    mode: str = "combined_guided",
    max_candidates: int = 6,
    seed: int = 42,
    binary_path: Path = BINARY_PATH,
) -> Dict[str, Any]:
    """Invoke the C++20 guided_mitm engine via stdin JSON and return parsed JSON output."""
    exe = ensure_guided_mitm_binary(binary_path)
    payload = {
        "starting_values": [int(x) for x in starting_values],
        "targets": [int(x) for x in targets],
        "value_limit": int(value_limit),
        "cost_bound": int(cost_bound),
        "margin": int(margin),
        "budget_ms": int(budget_ms),
        "mode": str(mode),
        "max_candidates": int(max_candidates),
        "seed": int(seed),
    }
    timeout_s = max(4.0, (budget_ms / 1000.0) * 4.0 + 2.0)
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            [str(exe)],
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {
            "status": "timeout",
            "mode": mode,
            "cpu_seconds": time.perf_counter() - t0,
            "candidates": [],
        }

    if proc.returncode != 0 or not proc.stdout.strip():
        return {
            "status": f"error_rc_{proc.returncode}",
            "mode": mode,
            "stderr": proc.stderr[:500],
            "cpu_seconds": time.perf_counter() - t0,
            "candidates": [],
        }
    return json.loads(proc.stdout)


# ---------------------------------------------------------------------------
# DAG Extraction, Verification, Pruning & Structural Metrics
# ---------------------------------------------------------------------------

def extract_incumbent_graph(
    puzzle: Puzzle,
    incumbent: Any,
) -> Tuple[Dict[int, Tuple[str, int, int]], List[List[Any]]]:
    """Normalize an incumbent (producers list, graph dict, or physical program) to a live DAG.

    Returns (live_graph, live_producers) where live_producers is pruned via ordered()
    and strictly verified with checked().
    """
    raw_graph: Dict[int, Tuple[str, int, int]] = {}
    if isinstance(incumbent, dict):
        for v, spec in incumbent.items():
            op, a, b = spec
            raw_graph[int(v)] = (str(op), int(a), int(b))
    elif isinstance(incumbent, (list, tuple)) and incumbent:
        first = incumbent[0]
        if isinstance(first, (list, tuple)) and len(first) == 4 and isinstance(first[0], str):
            # Physical program: [op, i, j, dest]
            raw_graph = recipes(puzzle, incumbent)
        else:
            # Producers list: [v, op, a, b]
            for item in incumbent:
                v, op, a, b = item
                raw_graph[int(v)] = (str(op), int(a), int(b))
    elif isinstance(incumbent, (list, tuple)) and not incumbent:
        raw_graph = {}
    else:
        raise TypeError(f"Unsupported incumbent type: {type(incumbent)}")

    live_producers = canonicalize_and_verify_dag(puzzle, raw_graph)
    live_graph = {int(v): (str(op), int(a), int(b)) for v, op, a, b in live_producers}
    return live_graph, live_producers


def canonicalize_and_verify_dag(
    puzzle: Puzzle,
    graph: Dict[int, Tuple[str, int, int]],
) -> List[List[Any]]:
    """Prune dead nodes via ordered(), verify acyclicity, exact arithmetic, bounds, and coverage.

    Raises ValueError if the DAG is cyclic, invalid, out of range, or misses any target.
    """
    initial = set(int(x) for x in puzzle.starting_values)
    targets = [int(t) for t in puzzle.targets]
    order = ordered(initial, targets, graph)
    if order is None:
        raise ValueError(f"Cyclic or incomplete DAG for puzzle {puzzle.id}")

    producers: List[List[Any]] = []
    avail = set(initial)
    for v in order:
        op, a, b = graph[v]
        if a not in avail or b not in avail:
            raise ValueError(f"Operand not available before {v}: ({op}, {a}, {b})")
        if v in avail:
            raise ValueError(f"Duplicate production of {v}")
        res = checked(op, a, b, puzzle.value_limit)
        if res != v or not (1 <= res <= puzzle.value_limit):
            raise ValueError(f"Arithmetic mismatch: {a} {op} {b} = {res} != {v}")
        avail.add(v)
        producers.append([int(v), str(op), int(a), int(b)])

    missing = set(targets) - avail
    if missing:
        raise ValueError(f"Uncovered targets for {puzzle.id}: {sorted(missing)[:5]}")
    return producers


def compute_dag_metrics(
    puzzle: Puzzle,
    producers: Sequence[Sequence[Any]],
    incumbent_intermediates: Set[int],
) -> Tuple[int, int, float]:
    """Compute (shared_hubs, private_producers, useful_overlap) on live producers."""
    target_set = set(int(t) for t in puzzle.targets)
    consumers: Dict[int, Set[int]] = defaultdict(set)
    for v, _op, a, b in producers:
        consumers[int(a)].add(int(v))
        consumers[int(b)].add(int(v))

    shared_hubs = 0
    private_producers = 0
    cand_inter: Set[int] = set()
    for v, _op, _a, _b in producers:
        vi = int(v)
        if vi in target_set:
            continue
        cand_inter.add(vi)
        deg = len(consumers[vi])
        if deg >= 2:
            shared_hubs += 1
        elif deg == 1:
            private_producers += 1

    union = cand_inter | incumbent_intermediates
    if not union:
        overlap = 1.0
    else:
        overlap = round(len(cand_inter & incumbent_intermediates) / len(union), 4)
    return shared_hubs, private_producers, overlap


# ---------------------------------------------------------------------------
# Marginal Cost Attribution & High-Value Multi-Target Block Discovery
# ---------------------------------------------------------------------------

def compute_block_attribution(
    initial: Set[int],
    all_targets: Sequence[int],
    live_graph: Dict[int, Tuple[str, int, int]],
    block_targets: Set[int],
) -> Tuple[int, Set[int], Set[int], int]:
    """Compute exact marginal cost C(S) of a target subset S on the live incumbent DAG.

    Returns:
      - marginal_cost: |exclusive_nodes(S)|
      - surviving_nodes: live nodes still needed for all_targets \\ S
      - exclusive_nodes: live nodes that become dead when S is removed
      - exclusive_private: count of private non-target producers inside exclusive_nodes
    """
    other_targets = [t for t in all_targets if t not in block_targets]
    surviving_order = ordered(initial, other_targets, live_graph) if other_targets else []
    if surviving_order is None:
        return 0, set(), set(), 0
    surviving_nodes = set(surviving_order)
    live_nodes = set(live_graph.keys())
    exclusive_nodes = live_nodes - surviving_nodes

    # Count private producers within exclusive_nodes
    consumers: Dict[int, Set[int]] = defaultdict(set)
    for v, (_op, a, b) in live_graph.items():
        consumers[a].add(v)
        consumers[b].add(v)
    all_target_set = set(all_targets)
    exclusive_private = sum(
        1 for v in exclusive_nodes
        if v not in all_target_set and len(consumers[v]) == 1
    )
    return len(exclusive_nodes), surviving_nodes, exclusive_nodes, exclusive_private


def identify_candidate_blocks(
    puzzle: Puzzle,
    live_graph: Dict[int, Tuple[str, int, int]],
    mode: str,
    min_cost: int = 3,
    max_cost: int = 45,
) -> List[Dict[str, Any]]:
    """Identify high-value single-target, hub-cone, and multi-target algebraic blocks.

    Operates on blocks with marginal cost C(S) in [min_cost, max_cost] (far beyond G10's
    size <= 12, target == 0 restriction!).
    """
    initial = set(int(x) for x in puzzle.starting_values)
    all_targets = sorted(set(int(t) for t in puzzle.targets))
    live_targets = [t for t in all_targets if t not in initial]
    if not live_targets:
        return []

    # Build ancestor sets and hub -> target cones
    target_ancestors: Dict[int, Set[int]] = {}
    node_target_cone: Dict[int, Set[int]] = defaultdict(set)
    for t in live_targets:
        anc_order = ordered(initial, [t], live_graph)
        anc = set(anc_order) if anc_order is not None else set()
        target_ancestors[t] = anc
        for node in anc:
            node_target_cone[node].add(t)

    consumers: Dict[int, Set[int]] = defaultdict(set)
    for v, (_op, a, b) in live_graph.items():
        consumers[a].add(v)
        consumers[b].add(v)

    raw_blocks: Dict[frozenset[int], str] = {}

    # 1. Single-target expensive chains
    single_costs: Dict[int, int] = {}
    for t in live_targets:
        c_t, _, _, _ = compute_block_attribution(initial, all_targets, live_graph, {t})
        single_costs[t] = c_t
        if min_cost <= c_t <= max_cost:
            raw_blocks[frozenset([t])] = "single_target"

    # 2. Hub-cone blocks (every shared hub h -> all targets depending on h)
    target_set = set(all_targets)
    for v in live_graph:
        if v in target_set:
            continue
        if len(consumers[v]) >= 2:
            cone = node_target_cone[v]
            if 2 <= len(cone) <= 8:
                raw_blocks.setdefault(frozenset(cone), "hub_cone")

    # 3. Target-pair algebraic blocks (high GCD, small diff, close ratio, or high private cost)
    scored_pairs: List[Tuple[float, int, int]] = []
    for i, ti in enumerate(live_targets):
        for tj in live_targets[i + 1 :]:
            g = math.gcd(ti, tj)
            diff = abs(ti - tj)
            ratio = max(ti, tj) / max(1, min(ti, tj))
            shared_anc = len(target_ancestors[ti] & target_ancestors[tj])
            pair_score = (
                (single_costs[ti] + single_costs[tj]) * 1.2
                + (3.0 if g > 2 else 0.0)
                + (2.5 if diff <= max(64, min(ti, tj) // 8) else 0.0)
                + (1.5 if ratio <= 3.0 else 0.0)
                + (2.0 if shared_anc > 0 else 0.0)
            )
            scored_pairs.append((pair_score, ti, tj))
    scored_pairs.sort(reverse=True)
    for _sc, ti, tj in scored_pairs[:16]:
        raw_blocks.setdefault(frozenset([ti, tj]), "target_pair")

    # 4. Target triples (top 3 expensive targets or top hub-linked triples)
    if len(live_targets) >= 3:
        by_cost = sorted(live_targets, key=lambda t: (-single_costs[t], t))
        raw_blocks.setdefault(frozenset(by_cost[:3]), "target_triple")
        if len(live_targets) >= 4:
            raw_blocks.setdefault(frozenset(by_cost[:4]), "target_quad")

    # 5. Global block (if whole puzzle fits within max_cost and <= 12 targets)
    if len(live_targets) <= 12 and len(live_graph) <= max_cost:
        raw_blocks[frozenset(live_targets)] = "global_block"

    # Evaluate exact marginal cost for every candidate block
    blocks: List[Dict[str, Any]] = []
    for bset, btype in raw_blocks.items():
        c_s, surviving, exclusive, excl_priv = compute_block_attribution(
            initial, all_targets, live_graph, set(bset)
        )
        if not (min_cost <= c_s <= max_cost):
            continue
        # Mode-specific priority score: rank by cost-per-target & private density so
        # inefficient single-target or 2-target chains (e.g. marginal_cost=7 on 1 target)
        # are NEVER starved behind huge 4-target blocks with lower per-target waste!
        cost_per_target = float(c_s) / max(1, len(bset))
        priv_density = float(excl_priv) / max(1, len(bset))
        if mode == "cost_guided":
            priority = cost_per_target * 2.0 + 0.15 * float(c_s)
        elif mode == "reuse_guided":
            hub_bonus = 4.0 if btype == "hub_cone" else (2.0 if len(bset) >= 2 else 0.0)
            priority = cost_per_target * 1.8 + hub_bonus + 2.5 * priv_density
        else:  # combined_guided
            hub_bonus = 2.5 if btype in ("hub_cone", "target_pair", "global_block") else 0.0
            priority = cost_per_target * 2.0 + hub_bonus + 2.0 * priv_density + 0.1 * float(c_s)

        blocks.append(
            {
                "targets": sorted(bset),
                "block_type": btype,
                "marginal_cost": c_s,
                "surviving_nodes": surviving,
                "exclusive_nodes": exclusive,
                "exclusive_private": excl_priv,
                "priority": priority,
            }
        )

    blocks.sort(key=lambda b: (-b["priority"], -b["marginal_cost"], len(b["targets"])))
    return blocks


# ---------------------------------------------------------------------------
# Grafting & Standardized Candidate Packaging
# ---------------------------------------------------------------------------

def graft_subdag_and_package(
    puzzle: Puzzle,
    surviving_graph: Dict[int, Tuple[str, int, int]],
    sub_producers: Sequence[Sequence[Any]],
    *,
    incumbent_cost: int,
    incumbent_intermediates: Set[int],
    method: str,
    strategy: str,
    cpu_seconds: float,
) -> Optional[Dict[str, Any]]:
    """Graft a synthesized sub-DAG onto surviving_graph, prune, verify, and package."""
    merged: Dict[int, Tuple[str, int, int]] = dict(surviving_graph)
    for v, op, a, b in sub_producers:
        vi = int(v)
        if vi not in merged:
            merged[vi] = (str(op), int(a), int(b))
    try:
        producers = canonicalize_and_verify_dag(puzzle, merged)
    except ValueError:
        return None
    return package_global_candidate(
        puzzle,
        producers,
        incumbent_cost=incumbent_cost,
        incumbent_intermediates=incumbent_intermediates,
        method=method,
        strategy=strategy,
        cpu_seconds=cpu_seconds,
    )


def package_global_candidate(
    puzzle: Puzzle,
    producers: Sequence[Sequence[Any]],
    *,
    incumbent_cost: int,
    incumbent_intermediates: Set[int],
    method: str,
    strategy: str,
    cpu_seconds: float,
) -> Dict[str, Any]:
    """Package a strictly-verified global DAG into the standardized G12 candidate dict."""
    prods = [[int(v), str(op), int(a), int(b)] for v, op, a, b in producers]
    shared_hubs, private_producers, useful_overlap = compute_dag_metrics(
        puzzle, prods, incumbent_intermediates
    )
    dag_cost = len(prods)
    return {
        "puzzle_id": puzzle.id,
        "method": method,
        "strategy": strategy,
        "producers": prods,
        "global_dag_cost": dag_cost,
        "incumbent_dag_cost": incumbent_cost,
        "structural_gap": dag_cost - incumbent_cost,
        "shared_hubs": shared_hubs,
        "private_producers": private_producers,
        "useful_overlap": useful_overlap,
        "candidate_hash": signature(prods),
        "cpu_seconds": round(max(0.0, float(cpu_seconds)), 6),
    }


# ---------------------------------------------------------------------------
# Main Orchestrator: 4 Clean Ablation Modes
# ---------------------------------------------------------------------------

def synthesize_guided(
    puzzle: Puzzle,
    incumbent: Any,
    *,
    mode: str = "combined_guided",
    budget_s: float = 2.0,
    margin: int = 4,
    family: str = "auto",
    max_candidates: int = 12,
    seed: int = 42,
) -> Dict[str, Any]:
    """Run G12 Incumbent-Guided Macro & Bidirectional Search in one of 4 ablation modes.

    Modes:
      - unguided        : G11 A2 + G11 A3 ab initio only
      - cost_guided     : Incumbent-cost-bounded block re-synthesis (cost bound only)
      - reuse_guided    : Hub-unsharing & multi-target blocks + reuse/private scoring
      - combined_guided : Cost-bounded B&B + reuse/private scoring + restarts + G11 global
    """
    if mode not in VALID_MODES:
        raise ValueError(f"Invalid mode {mode!r}; expected one of {VALID_MODES}")

    t_start = time.perf_counter()
    deadline = t_start + max(0.05, float(budget_s))

    inc_graph, inc_producers = extract_incumbent_graph(puzzle, incumbent)
    inc_cost = len(inc_producers)
    target_set = set(int(t) for t in puzzle.targets)
    inc_intermediates = {int(v) for v, _op, _a, _b in inc_producers if int(v) not in target_set}

    by_hash: Dict[str, Dict[str, Any]] = {}

    def add_cand(c: Optional[Dict[str, Any]]) -> None:
        if c is None:
            return
        h = c["candidate_hash"]
        if h not in by_hash or c["global_dag_cost"] < by_hash[h]["global_dag_cost"]:
            by_hash[h] = c

    # -----------------------------------------------------------------------
    # Mode 1: unguided (G11 A2 + G11 A3 ab initio baseline control)
    # -----------------------------------------------------------------------
    if mode == "unguided":
        macro_budget = max(0.05, budget_s * 0.55)
        bidir_budget_ms = max(50, int(budget_s * 0.40 * 1000))

        t0 = time.perf_counter()
        macro_cands = synthesize_macro(puzzle, family=family, budget_s=macro_budget)
        t_macro = time.perf_counter() - t0
        for mc in macro_cands[:max_candidates]:
            try:
                g = {int(v): (str(op), int(a), int(b)) for v, op, a, b in mc["producers"]}
                prods = canonicalize_and_verify_dag(puzzle, g)
                add_cand(
                    package_global_candidate(
                        puzzle,
                        prods,
                        incumbent_cost=inc_cost,
                        incumbent_intermediates=inc_intermediates,
                        method="macro_synthesis",
                        strategy=f"unguided:{mc.get('strategy', 'macro')}",
                        cpu_seconds=t_macro,
                    )
                )
            except ValueError:
                continue

        if time.perf_counter() < deadline:
            bres = synthesize_bidirectional(
                puzzle.starting_values,
                puzzle.targets,
                puzzle.value_limit,
                puzzle_id=puzzle.id,
                family=family,
                budget_ms=bidir_budget_ms,
                max_candidates=max(4, max_candidates // 2),
                verify=True,
            )
            for bc in bres.get("candidates", []):
                try:
                    g = {int(v): (str(op), int(a), int(b)) for v, op, a, b in bc["producers"]}
                    prods = canonicalize_and_verify_dag(puzzle, g)
                    add_cand(
                        package_global_candidate(
                            puzzle,
                            prods,
                            incumbent_cost=inc_cost,
                            incumbent_intermediates=inc_intermediates,
                            method="bidirectional_cpp",
                            strategy=f"unguided:{bc.get('schedule', 'bidir')}",
                            cpu_seconds=float(bres.get("cpu_seconds", 0.0)),
                        )
                    )
                except ValueError:
                    continue

    # -----------------------------------------------------------------------
    # Modes 2, 3, 4: cost_guided / reuse_guided / combined_guided
    # -----------------------------------------------------------------------
    else:
        ensure_guided_mitm_binary()

        # Working incumbent (in combined_guided we iteratively chain strict improvements!)
        work_graph = dict(inc_graph)
        work_cost = inc_cost
        initial = set(int(x) for x in puzzle.starting_values)

        # Reserve a small slice (15%) for G11 global ab initio diversity in combined_guided
        guided_deadline = (
            t_start + budget_s * 0.85 if mode == "combined_guided" else deadline
        )

        # Up to 4 passes if iterative improvement finds a strictly better DAG
        max_passes = 4 if mode == "combined_guided" else 1
        blocks_evaluated = 0

        for pass_idx in range(max_passes):
            if time.perf_counter() >= guided_deadline:
                break
            blocks = identify_candidate_blocks(
                puzzle, work_graph, mode=mode, min_cost=3, max_cost=45
            )
            if not blocks:
                # Fallback: allow smaller blocks (min_cost=1) on tiny puzzles
                blocks = identify_candidate_blocks(
                    puzzle, work_graph, mode=mode, min_cost=1, max_cost=45
                )

            improved_this_pass = False
            max_blocks = min(len(blocks), 14)
            for bi, blk in enumerate(blocks[:max_blocks]):
                rem_s = guided_deadline - time.perf_counter()
                if rem_s <= 0.02:
                    break

                blocks_left = max(1, max_blocks - bi)
                per_block_ms = int(min(300.0, max(30.0, (rem_s / blocks_left) * 1000.0)))

                surviving_nodes = blk["surviving_nodes"]
                surviving_graph = {v: work_graph[v] for v in surviving_nodes}
                context_vals = sorted(initial | surviving_nodes)

                t_call = time.perf_counter()
                res = run_guided_mitm(
                    context_vals,
                    blk["targets"],
                    puzzle.value_limit,
                    cost_bound=blk["marginal_cost"],
                    margin=margin,
                    budget_ms=per_block_ms,
                    mode=mode,
                    max_candidates=6,
                    seed=seed + pass_idx * 1009 + bi * 37,
                )
                call_s = time.perf_counter() - t_call
                blocks_evaluated += 1

                best_local: Optional[Dict[str, Any]] = None
                for cand in res.get("candidates", []):
                    strat = f"{mode}:{blk['block_type']}:{cand.get('strategy', 'mitm')}"
                    packaged = graft_subdag_and_package(
                        puzzle,
                        surviving_graph,
                        cand.get("producers", []),
                        incumbent_cost=inc_cost,
                        incumbent_intermediates=inc_intermediates,
                        method="guided_search",
                        strategy=strat,
                        cpu_seconds=call_s,
                    )
                    if packaged is None:
                        continue
                    add_cand(packaged)
                    if best_local is None or packaged["global_dag_cost"] < best_local["global_dag_cost"]:
                        best_local = packaged

                # Iterative chaining in combined_guided when a block strictly improves work_cost
                if (
                    mode == "combined_guided"
                    and best_local is not None
                    and best_local["global_dag_cost"] < work_cost
                ):
                    work_graph = {
                        int(v): (str(op), int(a), int(b))
                        for v, op, a, b in best_local["producers"]
                    }
                    work_cost = best_local["global_dag_cost"]
                    improved_this_pass = True
                    break  # Recompute blocks & surviving_nodes on updated work_graph

            if not improved_this_pass:
                break

        # In combined_guided, also add a quick G11 global diversity slice if budget remains
        rem_global = deadline - time.perf_counter()
        if mode == "combined_guided" and rem_global > 0.08:
            t0 = time.perf_counter()
            macro_cands = synthesize_macro(
                puzzle, family=family, budget_s=min(0.25, rem_global * 0.5)
            )
            t_macro = time.perf_counter() - t0
            for mc in macro_cands[:3]:
                try:
                    g = {int(v): (str(op), int(a), int(b)) for v, op, a, b in mc["producers"]}
                    prods = canonicalize_and_verify_dag(puzzle, g)
                    add_cand(
                        package_global_candidate(
                            puzzle,
                            prods,
                            incumbent_cost=inc_cost,
                            incumbent_intermediates=inc_intermediates,
                            method="macro_synthesis",
                            strategy=f"combined_guided:g11_{mc.get('strategy', 'macro')}",
                            cpu_seconds=t_macro,
                        )
                    )
                except ValueError:
                    continue

            rem_bidir = deadline - time.perf_counter()
            if rem_bidir > 0.06:
                bres = synthesize_bidirectional(
                    puzzle.starting_values,
                    puzzle.targets,
                    puzzle.value_limit,
                    puzzle_id=puzzle.id,
                    family=family,
                    budget_ms=max(40, int(min(0.25, rem_bidir * 0.8) * 1000)),
                    max_candidates=3,
                    verify=True,
                )
                for bc in bres.get("candidates", []):
                    try:
                        g = {int(v): (str(op), int(a), int(b)) for v, op, a, b in bc["producers"]}
                        prods = canonicalize_and_verify_dag(puzzle, g)
                        add_cand(
                            package_global_candidate(
                                puzzle,
                                prods,
                                incumbent_cost=inc_cost,
                                incumbent_intermediates=inc_intermediates,
                                method="bidirectional_cpp",
                                strategy=f"combined_guided:g11_{bc.get('schedule', 'bidir')}",
                                cpu_seconds=float(bres.get("cpu_seconds", 0.0)),
                            )
                        )
                    except ValueError:
                        continue

    # Rank candidates according to mode objective
    def sort_key(c: Dict[str, Any]) -> Tuple[Any, ...]:
        if mode == "reuse_guided":
            sc = c["global_dag_cost"] - 0.5 * c["shared_hubs"] + 0.3 * c["private_producers"]
            return (round(sc, 6), c["structural_gap"], -c["shared_hubs"], c["candidate_hash"])
        if mode == "combined_guided":
            sc = c["global_dag_cost"] - 0.35 * c["shared_hubs"] + 0.2 * c["private_producers"]
            return (c["structural_gap"], round(sc, 6), -c["shared_hubs"], c["candidate_hash"])
        return (c["structural_gap"], -c["shared_hubs"], c["candidate_hash"])

    ranked = sorted(by_hash.values(), key=sort_key)[:max_candidates]
    total_s = round(time.perf_counter() - t_start, 6)
    best = ranked[0] if ranked else None

    return {
        "puzzle_id": puzzle.id,
        "mode": mode,
        "incumbent_dag_cost": inc_cost,
        "best_dag_cost": best["global_dag_cost"] if best else None,
        "best_structural_gap": best["structural_gap"] if best else None,
        "num_candidates": len(ranked),
        "cpu_seconds": total_s,
        "candidates": ranked,
    }


# ---------------------------------------------------------------------------
# H2 — Expanded Subtraction & Overshoot-Correction Search (Strictly Positive)
# ---------------------------------------------------------------------------

def _subtraction_overshoot_subdag(
    context_vals: Sequence[int],
    block_targets: Sequence[int],
    value_limit: int,
    cost_bound: int,
    margin: int = 3,
) -> List[List[List[Any]]]:
    """Explore strictly-positive subtraction-rich derivations of block_targets from context_vals.

    Implements H2 (A1 Root Cause 3):
      1. Direct 1-step subtraction from larger context values: t = u - v
      2. Overshoot-and-correct product: t = a * b - r (where a*b > t, a*b <= value_limit, r in context)
      3. Overshoot-and-correct sum/double: t = (u + v) - r or t = u - (v - w)
      4. Nearby-target subtraction chaining: build larger target t_hi, then t_lo = t_hi - d
      5. Factor-with-positive-residual-subtraction: find small r in context with (t + r) divisible by a in context,
         so q = (t + r) // a; if q in context -> p = a * q, t = p - r (2 ops!).
    All intermediate values strictly satisfy 1 <= v <= value_limit.
    """
    avail = set(int(x) for x in context_vals)
    sorted_ctx = sorted(avail)
    small_ctx = [x for x in sorted_ctx if x <= 10**6][:80]
    results: List[List[List[Any]]] = []

    def derive_one(t: int, known: Set[int], sorted_k: List[int]) -> List[List[List[Any]]]:
        """Return candidate 1-op, 2-op, and 3-op subtraction-rich producer chains for t."""
        if t in known:
            return [[]]
        found: List[List[List[Any]]] = []
        # 1-step direct: u - v = t  <=> u = t + v
        for v in sorted_k:
            u = t + v
            if u <= value_limit and u in known:
                found.append([[t, "-", u, v]])
                if len(found) >= 3:
                    return found
        # 2-step overshoot product: t = a * b - r  <=> (t + r) = a * b (both a, b, r in known!)
        for r in small_ctx:
            if r not in known:
                continue
            s = t + r
            if s > value_limit:
                continue
            # Check if s = a * b for a, b in known
            for a in sorted_k:
                if a <= 1 or a * a > s:
                    if a * a > s:
                        break
                    continue
                if s % a == 0:
                    b = s // a
                    if b in known and s not in known:
                        found.append([[s, "*", a, b], [t, "-", s, r]])
                        if len(found) >= 4:
                            return found
        # 2-step upper-value minus 1-step diff: t = u - d where u > t in known and d = u - t is 1 op from known!
        upper = [u for u in sorted_k if u > t][:40]
        for u in upper:
            d = u - t
            if d in known:
                found.append([[t, "-", u, d]])
                continue
            # Check d = a + b, a - b, a * b, a / b in known
            for a in sorted_k[:90]:
                # a + b = d
                if a < d and (d - a) in known:
                    found.append([[d, "+", a, d - a], [t, "-", u, d]])
                    break
                # a - b = d -> b = a - d
                if a > d and (a - d) in known:
                    found.append([[d, "-", a, a - d], [t, "-", u, d]])
                    break
                # a * b = d
                if a > 1 and d % a == 0 and (d // a) in known:
                    found.append([[d, "*", a, d // a], [t, "-", u, d]])
                    break
                # a / b = d -> a % d == 0
                if d > 0 and a > d and a % d == 0 and (a // d) in known:
                    found.append([[d, "/", a, a // d], [t, "-", u, d]])
                    break
            if len(found) >= 6:
                break
        # 2-step overshoot sum: t = (u + v) - r where r in small_ctx, s = t + r = u + v
        for r in small_ctx[:30]:
            if r not in known:
                continue
            s = t + r
            if s > value_limit or s in known:
                continue
            for u in sorted_k:
                if u >= s:
                    break
                v = s - u
                if v >= u and v in known:
                    found.append([[s, "+", u, v], [t, "-", s, r]])
                    break
            if len(found) >= 8:
                break
        return found

    # Try descending target order (enabling nearby-target subtraction t_lo = t_hi - d!)
    desc_targets = sorted(set(int(t) for t in block_targets), reverse=True)
    # Build up to 2 full block derivations using subtraction-rich chains
    for variant_idx in range(2):
        known = set(avail)
        sorted_k = list(sorted_ctx)
        steps: List[List[Any]] = []
        ok = True
        for t in desc_targets:
            if t in known:
                continue
            chains = derive_one(t, known, sorted_k)
            if not chains:
                ok = False
                break
            pick = chains[min(variant_idx, len(chains) - 1)]
            for st in pick:
                v_st = st[0]
                if v_st not in known:
                    steps.append(st)
                    known.add(v_st)
                    sorted_k.append(v_st)
            sorted_k.sort()
            if len(steps) > cost_bound + margin:
                ok = False
                break
        if ok and steps and len(steps) <= cost_bound + margin:
            results.append(steps)
    return results


# ---------------------------------------------------------------------------
# E4 Causal Ablation Matrix: C0..C5 (Cost, Private Penalty, Subtraction, Compat)
# ---------------------------------------------------------------------------

ABLATION_CONFIGS: Dict[str, Dict[str, bool]] = {
    "C0": {"cost": False, "private_penalty": False, "sub_expansion": False, "compat": False},
    "C1": {"cost": True,  "private_penalty": False, "sub_expansion": False, "compat": False},
    "C2": {"cost": True,  "private_penalty": True,  "sub_expansion": False, "compat": False},
    "C3": {"cost": True,  "private_penalty": False, "sub_expansion": True,  "compat": False},
    "C4": {"cost": True,  "private_penalty": False, "sub_expansion": False, "compat": True},
    "C5": {"cost": True,  "private_penalty": True,  "sub_expansion": True,  "compat": True},
}


def compute_subtraction_share(producers: Sequence[Sequence[Any]]) -> float:
    if not producers:
        return 0.0
    subs = sum(1 for _v, op, _a, _b in producers if op == "-")
    return round(subs / len(producers), 4)


def synthesize_ablation_variant(
    puzzle: Puzzle,
    incumbent: Any,
    *,
    variant: str = "C5",
    budget_s: float = 2.0,
    margin: int = 4,
    family: str = "auto",
    max_candidates: int = 12,
    seed: int = 42,
) -> Dict[str, Any]:
    """Run G12 under exact causal ablation variant C0..C5 (Section 8).

    - C0: Unguided G11 (A2 Macro + A3 Bidirectional ab initio)
    - C1: Cost-guided only (seed-anchored, cost-bounded, no incumbent context)
    - C2: Cost + H1 Private-producer penalty (seed-anchored)
    - C3: Cost + H2 Expanded subtraction/overshoot (seed-anchored)
    - C4: Cost + H3 Incumbent compatibility (context-anchored block re-synthesis)
    - C5: Full G12 (Cost + H1 Private penalty + H2 Subtraction + H3 Compatibility)
    """
    if variant not in ABLATION_CONFIGS:
        raise ValueError(f"Unknown variant {variant!r}; expected one of {sorted(ABLATION_CONFIGS)}")
    cfg = ABLATION_CONFIGS[variant]

    t_start = time.perf_counter()
    deadline = t_start + max(0.05, float(budget_s))

    inc_graph, inc_producers = extract_incumbent_graph(puzzle, incumbent)
    inc_cost = len(inc_producers)
    target_set = set(int(t) for t in puzzle.targets)
    inc_intermediates = {int(v) for v, _op, _a, _b in inc_producers if int(v) not in target_set}
    initial = set(int(x) for x in puzzle.starting_values)

    by_hash: Dict[str, Dict[str, Any]] = {}

    def add_cand(c: Optional[Dict[str, Any]]) -> None:
        if c is None:
            return
        c["subtraction_share"] = compute_subtraction_share(c["producers"])
        h = c["candidate_hash"]
        if h not in by_hash or c["global_dag_cost"] < by_hash[h]["global_dag_cost"]:
            by_hash[h] = c

    # C0: pure unguided G11
    if not cfg["cost"]:
        res = synthesize_guided(
            puzzle, incumbent, mode="unguided", budget_s=budget_s,
            margin=margin, family=family, max_candidates=max_candidates, seed=seed,
        )
        for c in res["candidates"]:
            c["variant"] = variant
            c["subtraction_share"] = compute_subtraction_share(c["producers"])
        res["variant"] = variant
        return res

    ensure_guided_mitm_binary()

    # Non-compatible variants (C1, C2, C3): strictly seed-anchored (NO incumbent context),
    # testing cost bound (C1), private-producer penalty (C2), and subtraction overshoot (C3)!
    if not cfg["compat"]:
        # 1. Run guided_mitm from puzzle.starting_values ONLY with cost_bound = inc_cost
        mitm_mode = "reuse_guided" if cfg["private_penalty"] else "cost_guided"
        rem_ms = max(60, int(min(0.65 * budget_s, max(0.05, deadline - time.perf_counter())) * 1000))
        res_m = run_guided_mitm(
            sorted(initial),
            sorted(target_set - initial),
            puzzle.value_limit,
            cost_bound=inc_cost,
            margin=max(margin, inc_cost),
            budget_ms=rem_ms,
            mode=mitm_mode,
            max_candidates=max_candidates,
            seed=seed,
        )
        for cand in res_m.get("candidates", []):
            try:
                g = {int(v): (str(op), int(a), int(b)) for v, op, a, b in cand.get("producers", [])}
                prods = canonicalize_and_verify_dag(puzzle, g)
                add_cand(
                    package_global_candidate(
                        puzzle, prods, incumbent_cost=inc_cost,
                        incumbent_intermediates=inc_intermediates,
                        method="guided_search", strategy=f"{variant}:seed_mitm:{cand.get('strategy', 'mitm')}",
                        cpu_seconds=float(res_m.get("cpu_seconds", 0.0)),
                    )
                )
            except ValueError:
                continue

        # 2. Also pull G11 Macro/Bidirectional candidates and (for C2/C3) refine/rank them
        rem_s = deadline - time.perf_counter()
        if rem_s > 0.05:
            t0 = time.perf_counter()
            macro_cands = synthesize_macro(puzzle, family=family, budget_s=min(0.45, rem_s * 0.5))
            t_m = time.perf_counter() - t0
            for mc in macro_cands[:6]:
                try:
                    g = {int(v): (str(op), int(a), int(b)) for v, op, a, b in mc["producers"]}
                    prods = canonicalize_and_verify_dag(puzzle, g)
                    add_cand(
                        package_global_candidate(
                            puzzle, prods, incumbent_cost=inc_cost,
                            incumbent_intermediates=inc_intermediates,
                            method="macro_synthesis", strategy=f"{variant}:macro:{mc.get('strategy', 'macro')}",
                            cpu_seconds=t_m,
                        )
                    )
                except ValueError:
                    continue

        # 3. For C3 (sub_expansion without compat): apply subtraction overshoot polish on best seed-anchored candidate!
        if cfg["sub_expansion"] and by_hash and time.perf_counter() < deadline:
            best_seed = min(by_hash.values(), key=lambda c: c["global_dag_cost"])
            sg = {int(v): (str(op), int(a), int(b)) for v, op, a, b in best_seed["producers"]}
            sub_blks = identify_candidate_blocks(puzzle, sg, mode="cost_guided", min_cost=2, max_cost=25)
            for blk in sub_blks[:8]:
                if time.perf_counter() >= deadline:
                    break
                surv_g = {v: sg[v] for v in blk["surviving_nodes"]}
                ctx = sorted(initial | blk["surviving_nodes"])
                for sub_steps in _subtraction_overshoot_subdag(ctx, blk["targets"], puzzle.value_limit, blk["marginal_cost"], margin=2):
                    pkg = graft_subdag_and_package(
                        puzzle, surv_g, sub_steps, incumbent_cost=inc_cost,
                        incumbent_intermediates=inc_intermediates,
                        method="guided_search", strategy=f"{variant}:sub_overshoot",
                        cpu_seconds=time.perf_counter() - t_start,
                    )
                    if pkg is not None:
                        add_cand(pkg)
                        if pkg["global_dag_cost"] < len(sg):
                            sg = {int(v): (str(op), int(a), int(b)) for v, op, a, b in pkg["producers"]}

    # Compatible variants (C4, C5): incumbent-context-anchored large-block re-synthesis!
    else:
        work_graph = dict(inc_graph)
        work_cost = inc_cost
        mitm_mode = "combined_guided" if cfg["private_penalty"] else "cost_guided"
        max_passes = 5 if variant == "C5" else 2
        guided_deadline = t_start + budget_s * (0.90 if variant == "C5" else 0.95)

        for pass_idx in range(max_passes):
            if time.perf_counter() >= guided_deadline:
                break
            blocks = identify_candidate_blocks(puzzle, work_graph, mode=mitm_mode, min_cost=2, max_cost=45)
            if not blocks:
                blocks = identify_candidate_blocks(puzzle, work_graph, mode=mitm_mode, min_cost=1, max_cost=45)

            improved_this_pass = False
            max_blocks = min(len(blocks), 18)
            for bi, blk in enumerate(blocks[:max_blocks]):
                rem_s = guided_deadline - time.perf_counter()
                if rem_s <= 0.015:
                    break
                blocks_left = max(1, max_blocks - bi)
                per_block_ms = int(min(220.0, max(25.0, (rem_s / blocks_left) * 1000.0)))

                surviving_nodes = blk["surviving_nodes"]
                surviving_graph = {v: work_graph[v] for v in surviving_nodes}
                context_vals = sorted(initial | surviving_nodes)

                best_local: Optional[Dict[str, Any]] = None

                # H2 Subtraction overshoot expansion (in C5)
                if cfg["sub_expansion"]:
                    t_sub = time.perf_counter()
                    for sub_steps in _subtraction_overshoot_subdag(
                        context_vals, blk["targets"], puzzle.value_limit, blk["marginal_cost"], margin=margin
                    ):
                        pkg = graft_subdag_and_package(
                            puzzle, surviving_graph, sub_steps, incumbent_cost=inc_cost,
                            incumbent_intermediates=inc_intermediates,
                            method="guided_search", strategy=f"{variant}:sub_overshoot:{blk['block_type']}",
                            cpu_seconds=time.perf_counter() - t_sub,
                        )
                        if pkg is not None:
                            add_cand(pkg)
                            if best_local is None or pkg["global_dag_cost"] < best_local["global_dag_cost"]:
                                best_local = pkg

                # C++20 guided_mitm block re-synthesis
                t_call = time.perf_counter()
                res_m = run_guided_mitm(
                    context_vals,
                    blk["targets"],
                    puzzle.value_limit,
                    cost_bound=blk["marginal_cost"],
                    margin=margin,
                    budget_ms=per_block_ms,
                    mode=mitm_mode,
                    max_candidates=6,
                    seed=seed + pass_idx * 1009 + bi * 37,
                )
                call_s = time.perf_counter() - t_call
                for cand in res_m.get("candidates", []):
                    pkg = graft_subdag_and_package(
                        puzzle, surviving_graph, cand.get("producers", []),
                        incumbent_cost=inc_cost, incumbent_intermediates=inc_intermediates,
                        method="guided_search", strategy=f"{variant}:{blk['block_type']}:{cand.get('strategy', 'mitm')}",
                        cpu_seconds=call_s,
                    )
                    if pkg is not None:
                        add_cand(pkg)
                        if best_local is None or pkg["global_dag_cost"] < best_local["global_dag_cost"]:
                            best_local = pkg

                if best_local is not None and best_local["global_dag_cost"] < work_cost:
                    work_graph = {int(v): (str(op), int(a), int(b)) for v, op, a, b in best_local["producers"]}
                    work_cost = best_local["global_dag_cost"]
                    improved_this_pass = True
                    break

            if not improved_this_pass:
                break

    # Final ranking respecting H1 private penalty when enabled
    def rank_key(c: Dict[str, Any]) -> Tuple[Any, ...]:
        if cfg["private_penalty"]:
            pen = c["global_dag_cost"] + 0.35 * c["private_producers"] - 0.25 * c["shared_hubs"]
            return (c["structural_gap"], round(pen, 6), c["private_producers"], -c["shared_hubs"], c["candidate_hash"])
        return (c["structural_gap"], -c["shared_hubs"], c["candidate_hash"])

    ranked = sorted(by_hash.values(), key=rank_key)[:max_candidates]
    for c in ranked:
        c["variant"] = variant
    total_s = round(time.perf_counter() - t_start, 6)
    best = ranked[0] if ranked else None
    return {
        "puzzle_id": puzzle.id,
        "variant": variant,
        "mode": variant,
        "incumbent_dag_cost": inc_cost,
        "best_dag_cost": best["global_dag_cost"] if best else None,
        "best_structural_gap": best["structural_gap"] if best else None,
        "best_private_producers": best["private_producers"] if best else None,
        "best_shared_hubs": best["shared_hubs"] if best else None,
        "best_useful_overlap": best["useful_overlap"] if best else None,
        "best_subtraction_share": best["subtraction_share"] if best else None,
        "num_candidates": len(ranked),
        "cpu_seconds": total_s,
        "candidates": ranked,
    }

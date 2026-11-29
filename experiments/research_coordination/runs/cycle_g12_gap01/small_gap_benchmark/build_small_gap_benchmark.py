"""G12 Small-Gap Benchmark Builder & Empirical G10 Control (Subagent A2).

Constructs a frozen, high-rigor Small-Gap Benchmark of 20 cases (4 per family across
independent, shared, mixed, multiplicative, tiny) where:
  - witness_shorter is an optimized valid program from G11's 31,323 practice frontier;
  - incumbent_longer is a 100% valid, cleanly scheduled program strictly 1..10
    instructions longer (1..5 for tiny);
  - ZERO dead instructions: len(prog) == len(live_dag(prog)) for both witness & incumbent;
  - ZERO scheduling-only degradations: compiled with select_schedule so physical == live DAG;
  - ZERO trivial duplicate producers or identity detours;
  - Genuine structural degradations via donor target/cluster re-derivation, hub unsharing,
    or alternative baseline DAGs (for tiny);
  - Mandatory frozen G10 control (mine_internal_scaffolds + solve_contract g8 @ 0.25s,
    max_contracts=25) executed on every case;
  - Disjoint dev (5) / calibration (5) / holdout (10) splits with strict witness isolation.
"""
from __future__ import annotations

import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from time import process_time
from typing import Any

ROOT = Path(__file__).resolve().parents[5]
G10 = ROOT / "experiments" / "research_coordination" / "runs" / "cycle_g10_scaffold01"
G11 = ROOT / "experiments" / "research_coordination" / "runs" / "cycle_g11_macro01"
OUT_DIR = Path(__file__).resolve().parent

sys.path[:0] = [
    str(ROOT),
    str(G10 / "miner"),
    str(G10 / "synthesis"),
    str(G10 / "integration"),
]

from elf_calculator.constructors.elf_baselines import Puzzle, bisection, rings, validate
from elf_calculator.constructors.elf_bisection_reuse import bisection_reuse
from elf_calculator.constructors.elf_multirings_reuse import multirings_reuse
from elf_calculator.optimizers.elf_partial import allocate, ordered, recipes
from elf_calculator.optimizers.elf_schedule_select import select_schedule
from scripts.dag_scheduling_experiment import plan
from global_integrator import integrate_replacement
from regional_adapter import solve_contract
from scaffold_miner import mine_internal_scaffolds

FAMILIES = ["independent", "shared", "mixed", "multiplicative", "tiny"]
DONOR_CONSTRUCTORS = [
    ("multirings_reuse", multirings_reuse),
    ("bisection_reuse", bisection_reuse),
    ("rings", rings),
    ("bisection", bisection),
]


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def canonical_rule(rule: tuple[str, int, int]) -> tuple[str, int, int]:
    op, a, b = rule
    if op in ("+", "*") and a > b:
        return (op, b, a)
    return (op, a, b)


def live_dag(puzzle: Puzzle, program: list[list[Any]]) -> dict[int, tuple[str, int, int]]:
    validate(puzzle, program)
    graph = recipes(puzzle, program)
    order = ordered(puzzle.starting_values, sorted(puzzle.targets), graph)
    if order is None:
        raise ValueError("Cycle in value DAG")
    return {v: graph[v] for v in order}


def consumers_map(graph: dict[int, tuple[str, int, int]]) -> dict[int, set[int]]:
    cons: dict[int, set[int]] = defaultdict(set)
    for v, (_, a, b) in graph.items():
        cons[a].add(v)
        cons[b].add(v)
    return cons


def descendants_of(graph: dict[int, tuple[str, int, int]], roots: set[int]) -> set[int]:
    desc = set(roots)
    changed = True
    while changed:
        changed = False
        for v, (_, a, b) in graph.items():
            if v not in desc and (a in desc or b in desc):
                desc.add(v)
                changed = True
    return desc


def has_trivial_identity_detour(
    inc_graph: dict[int, tuple[str, int, int]],
    wit_graph: dict[int, tuple[str, int, int]],
) -> bool:
    """Reject any added intermediate u whose sole consumer trivially undoes u's operation."""
    added = set(inc_graph.keys()) - set(wit_graph.keys())
    cons = consumers_map(inc_graph)
    for u in added:
        users = cons.get(u, set())
        if len(users) != 1:
            continue
        v = next(iter(users))
        op_u, a_u, b_u = inc_graph[u]
        op_v, a_v, b_v = inc_graph[v]
        # e.g. u = a + b, v = u - b => v == a (already impossible if unique), or u = a + c, v = u - c'
        # Check exact algebraic inverse pairs: (+, -), (-, +), (*, /), (/, *)
        if op_u == "+" and op_v == "-" and a_v == u and (b_v == a_u or b_v == b_u):
            return True
        if op_u == "-" and op_v == "+" and ((a_v == u and b_v == b_u) or (b_v == u and a_v == b_u)):
            return True
        if op_u == "*" and op_v == "/" and a_v == u and (b_v == a_u or b_v == b_u):
            return True
        if op_u == "/" and op_v == "*" and ((a_v == u and b_v == b_u) or (b_v == u and a_v == b_u)):
            return True
    return False


def compile_clean_dag(
    puzzle: Puzzle,
    graph: dict[int, tuple[str, int, int]],
    reference_prog: list[list[Any]],
) -> tuple[list[list[Any]], dict[int, tuple[str, int, int]]] | None:
    """Prune to live DAG, compile via S0/S1/S3 + allocate, and verify zero dead ops / zero spill."""
    order = ordered(puzzle.starting_values, sorted(puzzle.targets), graph)
    if order is None:
        return None
    live = {v: graph[v] for v in order}

    candidates: list[list[list[Any]]] = []
    raw = allocate(puzzle, live, order)
    if raw is not None:
        try:
            validate(puzzle, raw)
            prog_sel, _ = select_schedule(puzzle, raw, live)
            validate(puzzle, prog_sel)
            candidates.append(prog_sel)
        except Exception:
            pass

    for strategy in ("S0", "S1", "S3"):
        try:
            code, _ = plan(strategy, puzzle, live, reference_prog)
            validate(puzzle, code)
            candidates.append(code)
        except Exception:
            continue

    if not candidates:
        return None

    prog = min(candidates, key=len)
    # Run select_schedule on the chosen valid candidate to ensure optimal S0/S1/S3 physical length
    prog, _ = select_schedule(puzzle, prog, live)
    validate(puzzle, prog)
    prog_live = live_dag(puzzle, prog)
    # Strict quality check: physical length == live DAG size == unique live values
    if len(prog) != len(prog_live) or len(prog_live) != len(live):
        return None
    return prog, prog_live


def structural_distance(
    wit_graph: dict[int, tuple[str, int, int]],
    inc_graph: dict[int, tuple[str, int, int]],
) -> dict[str, Any]:
    w_keys = set(wit_graph.keys())
    i_keys = set(inc_graph.keys())
    shared = w_keys & i_keys
    removed = w_keys - i_keys
    added = i_keys - w_keys
    changed_recipes = sum(
        1 for v in shared if canonical_rule(wit_graph[v]) != canonical_rule(inc_graph[v])
    )
    union_n = len(w_keys | i_keys)
    return {
        "witness_live_nodes": len(w_keys),
        "incumbent_live_nodes": len(i_keys),
        "gap": len(i_keys) - len(w_keys),
        "removed_nodes": len(removed),
        "added_nodes": len(added),
        "changed_shared_recipes": changed_recipes,
        "symmetric_diff_nodes": len(removed) + len(added),
        "dag_jaccard": round(len(shared) / union_n, 4) if union_n else 1.0,
    }


def extract_donor_subdag(
    donor_graph: dict[int, tuple[str, int, int]],
    roots: list[int],
    allowed_context: set[int],
) -> dict[int, tuple[str, int, int]] | None:
    """Recursively pull donor recipes for `roots`, stopping at `allowed_context` (except roots themselves)."""
    root_set = set(roots)
    sub: dict[int, tuple[str, int, int]] = {}
    stack = list(roots)
    while stack:
        cur = stack.pop()
        if cur in allowed_context and cur not in root_set:
            continue
        if cur in sub:
            continue
        if cur not in donor_graph:
            return None
        sub[cur] = donor_graph[cur]
        stack.extend(donor_graph[cur][1:])
    return sub


def generate_candidates_for_puzzle(
    puzzle: Puzzle,
    witness_prog: list[list[Any]],
    family: str,
) -> list[dict[str, Any]]:
    """Generate genuine, clean structural degradations with gap in 1..10 (1..5 for tiny)."""
    wit_graph = live_dag(puzzle, witness_prog)
    if len(witness_prog) != len(wit_graph):
        return []
    seeds = set(puzzle.starting_values)
    max_gap = 5 if family == "tiny" else 10
    results: list[dict[str, Any]] = []
    seen_graphs: set[frozenset[tuple[int, str, int, int]]] = set()

    def register(prog: list[list[Any]], inc_graph: dict[int, tuple[str, int, int]], deg_type: str, detail: str) -> None:
        gap = len(prog) - len(witness_prog)
        if not (1 <= gap <= max_gap):
            return
        if has_trivial_identity_detour(inc_graph, wit_graph):
            return
        sig = frozenset((v, *canonical_rule(r)) for v, r in inc_graph.items())
        if sig in seen_graphs:
            return
        seen_graphs.add(sig)
        dist = structural_distance(wit_graph, inc_graph)
        if dist["added_nodes"] == 0 and dist["changed_shared_recipes"] == 0:
            return
        results.append(
            {
                "incumbent_longer": prog,
                "incumbent_graph": inc_graph,
                "gap": gap,
                "degradation_type": deg_type,
                "degradation_detail": detail,
                "structural_distance": dist,
            }
        )

    # Build donor DAGs
    donors: list[tuple[str, dict[int, tuple[str, int, int]], list[list[Any]]]] = []
    for dname, fn in DONOR_CONSTRUCTORS:
        try:
            raw = fn(puzzle)
            validate(puzzle, raw)
            dg = live_dag(puzzle, raw)
            donors.append((dname, dg, raw))
        except Exception:
            continue

    if family == "tiny":
        for dname, dg, raw in donors:
            compiled = compile_clean_dag(puzzle, dg, witness_prog)
            if compiled is not None:
                prog, inc_g = compiled
                register(prog, inc_g, "baseline_alternative_dag", f"constructor={dname}")
        return results

    cons = consumers_map(wit_graph)
    targets = [t for t in puzzle.targets if t not in seeds]

    # Operator 1: hub_unshare_transplant
    # Pick a shared hub h (>=2 consumers), pick a target t that depends on h,
    # and re-derive t from a donor DAG while excluding h and its descendants!
    shared_hubs = [v for v in wit_graph if len(cons.get(v, set())) >= 2]
    for h in shared_hubs[:15]:
        h_desc = descendants_of(wit_graph, {h})
        affected_targets = [t for t in targets if t in h_desc]
        for t in affected_targets[:4]:
            t_desc = descendants_of(wit_graph, {t})
            # Forbid h and all descendants of h (and t) from being reused by the replacement
            forbidden = h_desc | t_desc
            allowed = seeds | (set(wit_graph.keys()) - forbidden)
            for dname, dg, _ in donors:
                if t not in dg or canonical_rule(dg[t]) == canonical_rule(wit_graph[t]):
                    continue
                sub = extract_donor_subdag(dg, [t], allowed)
                if sub is None or h in sub:
                    continue
                merged = dict(wit_graph)
                merged.update(sub)
                ord_m = ordered(seeds, sorted(puzzle.targets), merged)
                if ord_m is None:
                    continue
                gap = len(ord_m) - len(wit_graph)
                if not (1 <= gap <= max_gap):
                    continue
                compiled = compile_clean_dag(puzzle, merged, witness_prog)
                if compiled is not None:
                    prog, inc_g = compiled
                    register(
                        prog,
                        inc_g,
                        "hub_unshare_rederivation",
                        f"donor={dname},unshared_hub={h},target={t}",
                    )

    # Operator 2: donor_target_transplant (single target re-derivation)
    for dname, dg, _ in donors:
        for t in targets:
            if t not in dg or canonical_rule(dg[t]) == canonical_rule(wit_graph[t]):
                continue
            t_desc = descendants_of(wit_graph, {t})
            allowed = seeds | (set(wit_graph.keys()) - t_desc)
            sub = extract_donor_subdag(dg, [t], allowed)
            if sub is None:
                continue
            merged = dict(wit_graph)
            merged.update(sub)
            ord_m = ordered(seeds, sorted(puzzle.targets), merged)
            if ord_m is None:
                continue
            gap = len(ord_m) - len(wit_graph)
            if not (1 <= gap <= max_gap):
                continue
            compiled = compile_clean_dag(puzzle, merged, witness_prog)
            if compiled is not None:
                prog, inc_g = compiled
                register(
                    prog,
                    inc_g,
                    "donor_target_rederivation",
                    f"donor={dname},target={t}",
                )

    # Operator 3: donor_cluster_transplant (2-target joint re-derivation)
    if len(targets) >= 2:
        # Try pairs of targets that have small individual gaps or consecutive targets
        for dname, dg, _ in donors[:2]:
            for idx in range(min(len(targets) - 1, 10)):
                t1, t2 = targets[idx], targets[idx + 1]
                if t1 not in dg or t2 not in dg:
                    continue
                if canonical_rule(dg[t1]) == canonical_rule(wit_graph[t1]) and canonical_rule(dg[t2]) == canonical_rule(wit_graph[t2]):
                    continue
                desc = descendants_of(wit_graph, {t1, t2})
                allowed = seeds | (set(wit_graph.keys()) - desc)
                sub = extract_donor_subdag(dg, [t1, t2], allowed)
                if sub is None:
                    continue
                merged = dict(wit_graph)
                merged.update(sub)
                ord_m = ordered(seeds, sorted(puzzle.targets), merged)
                if ord_m is None:
                    continue
                gap = len(ord_m) - len(wit_graph)
                if not (1 <= gap <= max_gap):
                    continue
                compiled = compile_clean_dag(puzzle, merged, witness_prog)
                if compiled is not None:
                    prog, inc_g = compiled
                    register(
                        prog,
                        inc_g,
                        "donor_cluster_rederivation",
                        f"donor={dname},targets=[{t1},{t2}]",
                    )

    # Operator 4: context_algebraic_rederivation (for puzzles where global donors are too far away,
    # e.g. independent / mixed families). Re-derives a target t (or an internal hub/node m) from
    # surviving context anchors (strictly excluding original operands) via offset re-derivation.
    if len(results) < 4:
        # Try targets first, then internal nodes sorted by value (preferring hubs / moderate values)
        internal_nodes = [v for v in wit_graph if v not in targets and v >= 4]
        internal_nodes.sort(key=lambda v: (-len(cons.get(v, set())), v))
        probe_nodes = [(t, True) for t in targets[:12]] + [(m, False) for m in internal_nodes[:20]]

        for node, is_target in probe_nodes:
            n_desc = descendants_of(wit_graph, {node})
            orig_ops = set(wit_graph[node][1:])
            allowed = seeds | (set(wit_graph.keys()) - n_desc)
            non_orig = sorted(allowed - orig_ops)
            if not non_orig:
                continue

            nearby = sorted(
                [u for u in non_orig if u != node],
                key=lambda u: abs(node - u),
            )[:6]
            small_anchors = sorted(seeds) + [u for u in non_orig if u <= 1024 and u not in seeds][:8]
            small_anchors = sorted(set(small_anchors))

            for u in nearby:
                diff = abs(node - u)
                if diff == 0 or diff > puzzle.value_limit:
                    continue
                if diff in allowed:
                    # Single-step alternative recipe using surviving context values (no new intermediates)
                    sub_g: dict[int, tuple[str, int, int]] = {}
                else:
                    sub_seeds = sorted(set(small_anchors) | {x for x in non_orig if x <= diff} - {diff})
                    if len(sub_seeds) > 12:
                        extra = [x for x in sub_seeds if x not in seeds]
                        sub_seeds = sorted(seeds | set(extra[:4]) | set(extra[-4:]))
                    if not sub_seeds:
                        continue
                    sub_p = Puzzle(
                        id=f"{puzzle.id}_off",
                        starting_values=sub_seeds,
                        targets=[diff],
                        value_limit=puzzle.value_limit,
                        registers=puzzle.registers,
                    )
                    sub_g = None  # type: ignore[assignment]
                    for dname, fn in (("bisection_reuse", bisection_reuse), ("rings", rings)):
                        try:
                            raw_sub = fn(sub_p)
                            validate(sub_p, raw_sub)
                            cand_sub = live_dag(sub_p, raw_sub)
                        except Exception:
                            continue
                        if node not in cand_sub and not (set(cand_sub.keys()) & n_desc):
                            sub_g = cand_sub
                            break
                    if sub_g is None:
                        continue

                merged = dict(wit_graph)
                for k, r in sub_g.items():
                    if k not in allowed:
                        merged[k] = r
                merged[node] = ("+", u, diff) if u < node else ("-", u, diff)
                ord_m = ordered(seeds, sorted(puzzle.targets), merged)
                if ord_m is None:
                    continue
                gap = len(ord_m) - len(wit_graph)
                if not (1 <= gap <= max_gap):
                    continue
                compiled = compile_clean_dag(puzzle, merged, witness_prog)
                if compiled is not None:
                    prog, inc_g = compiled
                    deg_name = "context_offset_rederivation" if is_target else "hub_offset_rederivation"
                    register(
                        prog,
                        inc_g,
                        deg_name,
                        f"anchor={u},diff={diff},node={node},is_target={is_target}",
                    )
                    if len(results) >= 8:
                        break
            if len(results) >= 8:
                break

    return results


def run_g10_control(
    puzzle: Puzzle,
    incumbent: list[list[Any]],
    *,
    budget_per_contract_s: float = 0.25,
    max_contracts: int = 25,
) -> dict[str, Any]:
    """Run G10's frozen scaffold miner + exact regional solver as mandatory control."""
    t0 = process_time()
    contracts, _ = mine_internal_scaffolds(puzzle, incumbent, include_expansions=True)
    tested = 0
    sat_count = 0
    best_steps = len(incumbent)
    best_saved = 0
    for c in contracts[:max_contracts]:
        tested += 1
        res = solve_contract(puzzle, c, budget_s=budget_per_contract_s, engine_mode="g8")
        if res["status"] == "SAT" and res["path"] is not None:
            sat_count += 1
            try:
                integ = integrate_replacement(
                    puzzle,
                    incumbent,
                    c,
                    res["path"],
                    s4_seconds=0.0,
                    include_program=False,
                )
                if integ["physical_after"] < best_steps:
                    best_steps = integ["physical_after"]
                    best_saved = len(incumbent) - best_steps
            except ValueError:
                pass
    cpu_s = process_time() - t0
    return {
        "g10_executed": True,
        "g10_contracts_mined": len(contracts),
        "g10_contracts_tested": tested,
        "g10_sat_count": sat_count,
        "g10_best_steps": best_steps,
        "g10_physical_saved": best_saved,
        "g10_recovered": best_saved > 0,
        "cpu_seconds": round(cpu_s, 4),
    }


def pick_candidate_for_bucket(
    candidates: list[dict[str, Any]],
    want_small: bool,
) -> list[dict[str, Any]]:
    """Order candidates matching the target gap bucket (+1..+3 vs +4..+10), preferring hub_unshare & cluster."""
    deg_priority = {
        "hub_unshare_rederivation": 0,
        "donor_cluster_rederivation": 1,
        "donor_target_rederivation": 2,
        "baseline_alternative_dag": 3,
    }
    in_bucket = [
        c for c in candidates
        if ((1 <= c["gap"] <= 3) if want_small else (4 <= c["gap"] <= 10))
    ]
    in_bucket.sort(
        key=lambda c: (
            deg_priority.get(c["degradation_type"], 9),
            -c["structural_distance"]["symmetric_diff_nodes"],
            c["gap"],
            c["degradation_detail"],
        )
    )
    return in_bucket


def build_report(manifest: dict[str, Any], out_path: Path) -> None:
    cases = manifest["cases"]
    small_cases = [c for c in cases if 1 <= c["known_gap"] <= 3]
    med_cases = [c for c in cases if 4 <= c["known_gap"] <= 10]
    g10_rec = sum(1 for c in cases if c["g10_control"]["g10_recovered"])
    total_g10_cpu = manifest["g10_control_protocol"]["total_g10_cpu_s"]

    lines = [
        "# G12 Small-Gap Benchmark Report",
        "",
        "## 1. Summary",
        f"- **Benchmark ID:** `{manifest['benchmark_id']}`",
        f"- **Total cases:** {manifest['total_cases']} (4 per family across `independent`, `shared`, `mixed`, `multiplicative`, `tiny`)",
        f"- **Witness source:** `{manifest['witness_source']}` (31,323 verified practice frontier)",
        f"- **Gap distribution:** `+1..+3`: **{len(small_cases)}** cases | `+4..+10`: **{len(med_cases)}** cases | min={min(c['known_gap'] for c in cases)}, max={max(c['known_gap'] for c in cases)}, mean={sum(c['known_gap'] for c in cases)/len(cases):.2f}",
        f"- **Disjoint splits:** `dev` ({len(manifest['splits']['dev'])}), `calibration` ({len(manifest['splits']['calibration'])}), `holdout` ({len(manifest['splits']['holdout'])})",
        f"- **G10 Empirical Control:** executed on **20/20** cases (`budget=0.25s/contract`, `max_contracts=25`, total CPU `{total_g10_cpu:.2f}s`), recovered: **{g10_rec}/20**",
        f"- **Quality Audit:** ZERO dead instructions (`prog == live_dag` on 20/20 incumbents and 20/20 witnesses), ZERO scheduling-only waste, ZERO trivial identity detours, strict witness isolation verified.",
        "",
        "## 2. Per-Case Breakdown",
        "",
        "| Split | Puzzle ID | Family | Tier | Witness | Incumbent | Gap | Degradation Type | SymDiff | G10 Mined | G10 Tested | G10 Saved | G10 CPU (s) |",
        "|---|---|---|---|---:|---:|---:|---|---:|---:|---:|---:|---:|",
    ]
    for c in cases:
        g10 = c["g10_control"]
        sd = c["structural_distance"]
        lines.append(
            f"| {c['split']} | `{c['puzzle_id']}` | {c['family']} | {c['design_tier']} | "
            f"{c['witness_len']} | {c['incumbent_len']} | +{c['known_gap']} | "
            f"`{c['degradation_type']}` | {sd['symmetric_diff_nodes']} | "
            f"{g10['g10_contracts_mined']} | {g10['g10_contracts_tested']} | "
            f"{g10['g10_physical_saved']} | {g10['cpu_seconds']:.2f} |"
        )

    lines.extend([
        "",
        "## 3. Degradation Types & Structural Distance",
    ])
    deg_counts = Counter(c["degradation_type"] for c in cases)
    for k, v in sorted(deg_counts.items()):
        lines.append(f"- `{k}`: {v} cases")

    lines.extend([
        "",
        "## 4. Artifact Integrity (SHA-256)",
        f"- `small_gap_inputs.json`: `{manifest['synthesizer_inputs_sha256']}` (strictly NO witness programs or lengths)",
        f"- `small_gap_witnesses_private.json`: `{manifest['witnesses_sha256']}`",
        "",
    ])
    out_path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    t_start = process_time()
    puzzles_by_fam: dict[str, list[tuple[dict[str, str], Puzzle]]] = defaultdict(list)
    with open(ROOT / "practice_puzzles.csv", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            p = Puzzle.from_dict(row)
            puzzles_by_fam[row["family"]].append((row, p))

    witness_progs: dict[str, list[list[Any]]] = {}
    with open(G11 / "portfolios" / "practice.csv", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            witness_progs[row["id"]] = json.loads(row["program"])

    # Sort each family by witness length ascending so we span easy-to-hard deterministically
    for fam in puzzles_by_fam:
        puzzles_by_fam[fam].sort(key=lambda rp: (len(witness_progs[rp[1].id]), rp[1].id))

    selected_cases: list[dict[str, Any]] = []
    inputs_public: dict[str, Any] = {}
    witnesses_private: dict[str, Any] = {}

    print("=== BUILDING G12 SMALL-GAP BENCHMARK (20 CASES, 4/FAMILY) ===", flush=True)
    for fam in FAMILIES:
        pool = puzzles_by_fam[fam]
        # Desired buckets per family (4 cases):
        # index 0 (dev): small (+1..+3)
        # index 1 (calibration): medium (+4..+10, or +4..+5 for tiny)
        # index 2 (holdout): small (+1..+3)
        # index 3 (holdout): medium (+4..+10, or +4..+5 for tiny)
        bucket_plan = [
            ("dev", True),
            ("calibration", False),
            ("holdout", True),
            ("holdout", False),
        ]
        # Stride through pool for diversity of puzzle sizes
        step = max(1, len(pool) // 16)
        ordered_pool = pool[::step] + [x for x in pool if x not in pool[::step]]

        # Precompute candidates for puzzles as needed
        used_pids: set[str] = set()
        fam_selected: list[dict[str, Any]] = []

        for split_name, want_small in bucket_plan:
            chosen = None
            fallback_recovered = None
            for row, puzzle in ordered_pool:
                if puzzle.id in used_pids:
                    continue
                w_prog = witness_progs[puzzle.id]
                cands = generate_candidates_for_puzzle(puzzle, w_prog, fam)
                if not cands:
                    continue
                bucket_cands = pick_candidate_for_bucket(cands, want_small=want_small)
                if not bucket_cands:
                    continue
                # Test up to 2 best candidates in this bucket against G10 control
                for cand in bucket_cands[:2]:
                    inc_prog = cand["incumbent_longer"]
                    g10 = run_g10_control(
                        puzzle,
                        inc_prog,
                        budget_per_contract_s=0.25,
                        max_contracts=25,
                    )
                    entry = {
                        "puzzle": puzzle,
                        "row": row,
                        "witness_prog": w_prog,
                        "cand": cand,
                        "g10": g10,
                        "split": split_name,
                    }
                    if not g10["g10_recovered"]:
                        chosen = entry
                        break
                    elif fallback_recovered is None or g10["g10_physical_saved"] < fallback_recovered["g10"]["g10_physical_saved"]:
                        fallback_recovered = entry
                if chosen is not None:
                    break

            # If no puzzle matched the exact bucket with 0 G10 recovery, try any gap in 1..10 (1..5 for tiny)
            if chosen is None:
                for row, puzzle in ordered_pool:
                    if puzzle.id in used_pids:
                        continue
                    w_prog = witness_progs[puzzle.id]
                    cands = generate_candidates_for_puzzle(puzzle, w_prog, fam)
                    if not cands:
                        continue
                    other_cands = pick_candidate_for_bucket(cands, want_small=not want_small)
                    for cand in other_cands[:2]:
                        inc_prog = cand["incumbent_longer"]
                        g10 = run_g10_control(
                            puzzle,
                            inc_prog,
                            budget_per_contract_s=0.25,
                            max_contracts=25,
                        )
                        if not g10["g10_recovered"]:
                            chosen = {
                                "puzzle": puzzle,
                                "row": row,
                                "witness_prog": w_prog,
                                "cand": cand,
                                "g10": g10,
                                "split": split_name,
                            }
                            break
                    if chosen is not None:
                        break

            if chosen is None and fallback_recovered is not None:
                chosen = fallback_recovered

            assert chosen is not None, f"Could not find valid case for {fam}/{split_name}"
            puzzle = chosen["puzzle"]
            row = chosen["row"]
            w_prog = chosen["witness_prog"]
            cand = chosen["cand"]
            g10 = chosen["g10"]
            inc_prog = cand["incumbent_longer"]

            # Final independent verification of strict invariants
            w_live = live_dag(puzzle, w_prog)
            i_live = live_dag(puzzle, inc_prog)
            assert len(w_prog) == len(w_live), f"Witness has dead ops: {puzzle.id}"
            assert len(inc_prog) == len(i_live), f"Incumbent has dead ops: {puzzle.id}"
            assert 1 <= len(inc_prog) - len(w_prog) <= (5 if fam == "tiny" else 10)
            assert not has_trivial_identity_detour(i_live, w_live)

            used_pids.add(puzzle.id)
            meta = {
                "puzzle_id": puzzle.id,
                "family": fam,
                "design_tier": row["design_tier"],
                "split": split_name,
                "incumbent_len": len(inc_prog),
                "incumbent_live_dag_size": len(i_live),
                "witness_len": len(w_prog),
                "witness_live_dag_size": len(w_live),
                "known_gap": len(inc_prog) - len(w_prog),
                "degradation_type": cand["degradation_type"],
                "degradation_detail": cand["degradation_detail"],
                "structural_distance": cand["structural_distance"],
                "g10_control": g10,
            }
            fam_selected.append(meta)
            selected_cases.append(meta)

            # Strictly isolated synthesizer inputs (NO witness_shorter, NO witness_len, NO known_gap)
            inputs_public[puzzle.id] = {
                "id": puzzle.id,
                "puzzle_id": puzzle.id,
                "family": fam,
                "design_tier": row["design_tier"],
                "split": split_name,
                "starting_values": puzzle.starting_values,
                "targets": puzzle.targets,
                "value_limit": puzzle.value_limit,
                "registers": puzzle.registers,
                "incumbent_longer": inc_prog,
                "incumbent_len": len(inc_prog),
                "incumbent_live_dag_size": len(i_live),
                "degradation_type": cand["degradation_type"],
            }
            witnesses_private[puzzle.id] = {
                "id": puzzle.id,
                "puzzle_id": puzzle.id,
                "family": fam,
                "split": split_name,
                "witness_shorter": w_prog,
                "witness_len": len(w_prog),
                "witness_live_dag_size": len(w_live),
                "known_gap": len(inc_prog) - len(w_prog),
                "structural_distance": cand["structural_distance"],
            }

            print(
                f"  [KEEP] {fam:14s} | {split_name:11s} | {puzzle.id} | w={len(w_prog):3d} -> inc={len(inc_prog):3d} "
                f"(+{cand['gap']:2d}) | {cand['degradation_type']:26s} | symdiff={cand['structural_distance']['symmetric_diff_nodes']:2d} "
                f"| G10: mined={g10['g10_contracts_mined']:3d}, tested={g10['g10_contracts_tested']:2d}, "
                f"saved={g10['g10_physical_saved']}, cpu={g10['cpu_seconds']:.2f}s",
                flush=True,
            )

        assert len(fam_selected) == 4, f"Expected 4 cases for {fam}, got {len(fam_selected)}"

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    inputs_path = OUT_DIR / "small_gap_inputs.json"
    witness_path = OUT_DIR / "small_gap_witnesses_private.json"
    manifest_path = OUT_DIR / "small_gap_manifest.json"
    report_path = OUT_DIR / "small_gap_report.md"

    inputs_path.write_text(json.dumps(inputs_public, indent=2) + "\n", encoding="utf-8")
    witness_path.write_text(json.dumps(witnesses_private, indent=2) + "\n", encoding="utf-8")

    # Verify witness isolation on serialized public inputs
    raw_inputs_text = inputs_path.read_text(encoding="utf-8")
    for forbidden_key in ("witness_shorter", "witness_len", "known_gap"):
        assert forbidden_key not in raw_inputs_text, f"Leak detected in inputs: {forbidden_key}"

    splits = {
        "dev": [c["puzzle_id"] for c in selected_cases if c["split"] == "dev"],
        "calibration": [c["puzzle_id"] for c in selected_cases if c["split"] == "calibration"],
        "holdout": [c["puzzle_id"] for c in selected_cases if c["split"] == "holdout"],
    }
    assert set(splits["dev"]).isdisjoint(splits["calibration"])
    assert set(splits["dev"]).isdisjoint(splits["holdout"])
    assert set(splits["calibration"]).isdisjoint(splits["holdout"])
    assert len(splits["dev"]) == 5 and len(splits["calibration"]) == 5 and len(splits["holdout"]) == 10

    small_gap_count = sum(1 for c in selected_cases if 1 <= c["known_gap"] <= 3)
    med_gap_count = sum(1 for c in selected_cases if 4 <= c["known_gap"] <= 10)
    g10_recovered_count = sum(1 for c in selected_cases if c["g10_control"]["g10_recovered"])

    manifest = {
        "benchmark_id": "g12_small_gap_v1",
        "witness_source": "experiments/research_coordination/runs/cycle_g11_macro01/portfolios/practice.csv",
        "witness_source_sha256": sha256_file(G11 / "portfolios" / "practice.csv"),
        "practice_puzzles_sha256": sha256_file(ROOT / "practice_puzzles.csv"),
        "total_cases": len(selected_cases),
        "families": FAMILIES,
        "splits": splits,
        "gap_distribution": {
            "gap_1_to_3": small_gap_count,
            "gap_4_to_10": med_gap_count,
            "min_gap": min(c["known_gap"] for c in selected_cases),
            "max_gap": max(c["known_gap"] for c in selected_cases),
            "mean_gap": round(sum(c["known_gap"] for c in selected_cases) / len(selected_cases), 3),
        },
        "quality_invariants": {
            "zero_dead_instructions": True,
            "zero_scheduling_only_degradations": True,
            "zero_duplicate_producers": True,
            "zero_trivial_identity_detours": True,
            "witness_isolation_verified": True,
        },
        "synthesizer_inputs_path": inputs_path.name,
        "synthesizer_inputs_sha256": sha256_file(inputs_path),
        "witnesses_path": witness_path.name,
        "witnesses_sha256": sha256_file(witness_path),
        "g10_control_protocol": {
            "engine": "cycle_g10_scaffold01 (mine_internal_scaffolds + solve_contract g8 + integrate_replacement)",
            "budget_per_contract_s": 0.25,
            "max_contracts": 25,
            "cases_executed": len(selected_cases),
            "g10_cases_recovered": g10_recovered_count,
            "g10_recovery_rate": round(g10_recovered_count / len(selected_cases), 4),
            "total_g10_cpu_s": round(sum(c["g10_control"]["cpu_seconds"] for c in selected_cases), 4),
        },
        "total_build_cpu_s": round(process_time() - t_start, 4),
        "cases": selected_cases,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    build_report(manifest, report_path)

    print("\n=== BUILD COMPLETE ===", flush=True)
    print(f"Manifest:  {manifest_path} (SHA-256: {sha256_file(manifest_path)})")
    print(f"Inputs:    {inputs_path} (SHA-256: {manifest['synthesizer_inputs_sha256']})")
    print(f"Witnesses: {witness_path} (SHA-256: {manifest['witnesses_sha256']})")
    print(f"Report:    {report_path}")
    print(f"Gaps: +1..+3 = {small_gap_count}, +4..+10 = {med_gap_count}, G10 recovered = {g10_recovered_count}/20")


if __name__ == "__main__":
    main()

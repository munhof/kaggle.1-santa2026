"""E1 — Frontier Gap Analysis for G12 (Frontier-Gap Guided Search, Santa 2026).

Measures the exact structural gap (Delta_D = D_cand - D_inc) and physical gap
(Delta_L = L_cand - L_inc) between G11 ab-initio candidates (A2 macro synthesis
and A3 bidirectional C++20 synthesis) and incumbent programs across 3 cohorts:

  1. Cohort 1 — G11 E2 Benchmark (20 cases from cycle_g11_macro01/benchmarks/e2_results.jsonl;
     evaluated against degraded E2 incumbent AND cross-referenced against E2 witness).
  2. Cohort 2 — G9-improved & Optimized Practice Frontier (10 puzzles across all 5 families
     from cycle_g11_macro01/portfolios/practice.csv at 31,323 instructions, including
     practice_0143 and practice_0087).
  3. Cohort 3 — Scored Eligible Stratified Pilot (18 puzzles from
     cycle_g11_macro01/benchmarks/e3_scored_results.jsonl against the 12,372 baseline).

Invariants:
  - Never conflates structural DAG cost (D) with physical length (L).
  - Never estimates physical length on compilation failure: records null.
  - Compiles candidate DAGs via select_schedule (S0/S1/S3) WITHOUT falling back to 'original'.
  - Audits provenance on Cohort 3 (0 tkm2261 IDs).
"""
from __future__ import annotations

import csv
import hashlib
import json
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path
from time import process_time
from typing import Any

ROOT = Path(__file__).resolve().parents[5]
G11 = ROOT / "experiments" / "research_coordination" / "runs" / "cycle_g11_macro01"
OUT_DIR = Path(__file__).resolve().parent

sys.path[:0] = [
    str(ROOT),
    str(G11 / "macro_synthesis"),
    str(G11 / "bidirectional"),
    str(G11 / "integration"),
    str(G11 / "validator"),
]

from bidirectional_engine import synthesize_bidirectional
from circuit_integrator import _canonical_rule, clean_and_verify_dag
from elf_calculator.constructors.elf_baselines import Puzzle, validate
from elf_calculator.optimizers.elf_partial import ordered, recipes
from elf_calculator.optimizers.elf_schedule_select import select_schedule
from macro_generator import synthesize_macro
from validate_g11 import audit_provenance

# 10 optimized practice puzzles (2 per family), including G9-improved practice_0143 & practice_0087
COHORT2_PRACTICE_IDS: list[str] = [
    "practice_0143",  # shared, hard, G9-improved (len=135)
    "practice_0006",  # shared, medium (len=27)
    "practice_0087",  # mixed, hard, G9-improved (len=219)
    "practice_0118",  # mixed, medium (len=33)
    "practice_0038",  # independent, medium (len=35)
    "practice_0181",  # independent, hard (len=239)
    "practice_0170",  # multiplicative, medium (len=27)
    "practice_0097",  # multiplicative, hard (len=117)
    "practice_0098",  # tiny, easy (len=1)
    "practice_0039",  # tiny, easy (len=6)
]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def extract_live_dag(puzzle: Puzzle, program: list[list[Any]]) -> dict[int, tuple[str, int, int]]:
    """Extract canonical live value DAG from a validated physical program."""
    validate(puzzle, program)
    raw = recipes(puzzle, program)
    seeds = set(puzzle.starting_values)
    order = ordered(seeds, list(puzzle.targets), raw)
    if order is None:
        raise ValueError(f"Cycle detected in incumbent DAG for {puzzle.id}")
    return {v: _canonical_rule(*raw[v]) for v in order}


def dag_metrics(puzzle: Puzzle, graph: dict[int, tuple[str, int, int]]) -> dict[str, Any]:
    """Compute structural metrics of a live value DAG."""
    seeds = set(puzzle.starting_values)
    targets = set(puzzle.targets)

    # Topological depth
    memo: dict[int, int] = {s: 0 for s in seeds}

    def get_depth(v: int) -> int:
        if v in memo:
            return memo[v]
        _, a, b = graph[v]
        d = 1 + max(get_depth(a), get_depth(b))
        memo[v] = d
        return d

    max_depth = 0
    consumers: dict[int, set[int]] = defaultdict(set)
    op_counts: Counter[str] = Counter()
    for v, (op, a, b) in graph.items():
        d = get_depth(v)
        if d > max_depth:
            max_depth = d
        consumers[a].add(v)
        consumers[b].add(v)
        op_counts[op] += 1

    shared_hubs = sum(1 for v in graph if len(consumers[v]) >= 2)
    private_producers = len(graph) - shared_hubs
    toolkit_cost = sum(1 for v in graph if v not in targets)

    return {
        "dag_cost": len(graph),
        "depth": max_depth,
        "shared_hubs": shared_hubs,
        "private_producers": private_producers,
        "toolkit_cost": toolkit_cost,
        "op_counts": {op: op_counts.get(op, 0) for op in ("+", "-", "*", "/")},
    }


def overlap_metrics(
    puzzle: Puzzle,
    inc_graph: dict[int, tuple[str, int, int]],
    cand_graph: dict[int, tuple[str, int, int]],
) -> dict[str, Any]:
    """Compute value overlap, structural distance, Jaccard, and exact recipe overlap."""
    targets = set(puzzle.targets)
    v_inc = set(inc_graph.keys())
    v_cand = set(cand_graph.keys())

    inter = v_inc & v_cand
    union = v_inc | v_cand
    sym_diff = v_inc ^ v_cand

    nt_inc = v_inc - targets
    nt_cand = v_cand - targets
    nt_inter = nt_inc & nt_cand
    nt_union = nt_inc | nt_cand

    exact_recipes = sum(
        1
        for v in inter
        if _canonical_rule(*inc_graph[v]) == _canonical_rule(*cand_graph[v])
    )

    return {
        "useful_overlap": len(inter),
        "useful_overlap_frac": round(len(inter) / len(v_inc), 4) if v_inc else 1.0,
        "nontarget_useful_overlap": len(nt_inter),
        "nontarget_useful_overlap_frac": round(len(nt_inter) / len(nt_inc), 4) if nt_inc else 1.0,
        "structural_distance": len(sym_diff),
        "jaccard_similarity": round(len(inter) / len(union), 4) if union else 1.0,
        "nontarget_jaccard": round(len(nt_inter) / len(nt_union), 4) if nt_union else 1.0,
        "exact_recipe_overlap": exact_recipes,
        "exact_recipe_overlap_frac": round(exact_recipes / len(v_inc), 4) if v_inc else 1.0,
    }


def compile_candidate_strict(
    puzzle: Puzzle,
    incumbent_program: list[list[Any]],
    graph: dict[int, tuple[str, int, int]],
) -> tuple[int | None, str | None, dict[str, str]]:
    """Compile candidate DAG via select_schedule (S0/S1/S3) WITHOUT falling back to incumbent.

    Returns (physical_length_or_None, winning_scheduler_or_None, errors_dict).
    """
    if len(graph) == 0 and set(puzzle.targets) <= set(puzzle.starting_values):
        return 0, "trivial", {}

    _, meta = select_schedule(puzzle, incumbent_program, graph, enabled=True)
    sched_candidates = {
        k: v for k, v in meta.get("candidates", {}).items() if k in ("S0", "S1", "S3")
    }
    errors = {k: str(v) for k, v in meta.get("errors", {}).items()}
    if not sched_candidates:
        return None, None, errors
    winner = min(sched_candidates, key=lambda k: sched_candidates[k])
    return int(sched_candidates[winner]), winner, errors


def select_best_candidate(
    puzzle: Puzzle,
    raw_candidates: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Clean, verify, and select the lowest-DAG-cost valid candidate."""
    cleaned: list[dict[str, Any]] = []
    for c in raw_candidates:
        prods = c.get("producers")
        if prods is None:
            continue
        try:
            info = clean_and_verify_dag(puzzle, prods)
            cleaned.append(info)
        except (ValueError, TypeError, KeyError):
            continue
    if not cleaned:
        return None
    cleaned.sort(key=lambda x: (x["dag_cost"], x["candidate_hash"]))
    return cleaned[0]


def run_g11_synthesizers(
    puzzle: Puzzle,
    family: str,
    *,
    family_probs: dict[str, float] | None = None,
    confidence: float = 1.0,
    budget_s: float = 0.4,
) -> tuple[list[dict[str, Any]], float, list[dict[str, Any]], float]:
    """Run G11 A2 (macro) and A3 (bidirectional C++20) with matched budget."""
    t0 = process_time()
    a2_cands = synthesize_macro(
        puzzle,
        family=family,
        family_probs=family_probs,
        confidence=confidence,
        budget_s=budget_s,
    )
    a2_cpu = process_time() - t0

    t0 = process_time()
    a3_mode = family if confidence >= 0.70 else "auto"
    a3_res = synthesize_bidirectional(
        puzzle.starting_values,
        puzzle.targets,
        puzzle.value_limit,
        puzzle_id=puzzle.id,
        family=a3_mode,
        budget_ms=int(round(budget_s * 1000)),
        max_candidates=6,
    )
    a3_cands = a3_res["candidates"] if isinstance(a3_res, dict) else a3_res
    a3_cpu = process_time() - t0
    return a2_cands, a2_cpu, a3_cands, a3_cpu


def build_record(
    *,
    cohort: str,
    puzzle: Puzzle,
    family: str,
    method: str,
    inc_program: list[list[Any]],
    inc_graph: dict[int, tuple[str, int, int]],
    inc_metrics: dict[str, Any],
    cand_info: dict[str, Any] | None,
    synth_cpu_s: float,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a standardized gap analysis record."""
    inc_phys = len(inc_program)
    inc_dag = inc_metrics["dag_cost"]
    rec: dict[str, Any] = {
        "cohort": cohort,
        "puzzle_id": puzzle.id,
        "family": family,
        "method": method,
        "target_count": len(puzzle.targets),
        "seed_count": len(puzzle.starting_values),
        "incumbent_dag_cost": inc_dag,
        "incumbent_physical_length": inc_phys,
        "incumbent_spill_overhead": inc_phys - inc_dag,
        "incumbent_depth": inc_metrics["depth"],
        "incumbent_shared_hubs": inc_metrics["shared_hubs"],
        "incumbent_private_producers": inc_metrics["private_producers"],
        "incumbent_toolkit_cost": inc_metrics["toolkit_cost"],
        "incumbent_op_counts": inc_metrics["op_counts"],
        "synth_cpu_s": round(synth_cpu_s, 4),
    }

    if cand_info is None:
        rec.update(
            {
                "candidate_found": False,
                "candidate_hash": None,
                "candidate_dag_cost": None,
                "structural_gap": None,
                "candidate_physical_length": None,
                "physical_gap": None,
                "spill_overhead": None,
                "scheduler_winner": None,
                "scheduler_errors": {},
                "compile_cpu_s": 0.0,
                "candidate_depth": None,
                "candidate_shared_hubs": None,
                "candidate_private_producers": None,
                "candidate_toolkit_cost": None,
                "candidate_op_counts": None,
                "useful_overlap": None,
                "useful_overlap_frac": None,
                "nontarget_useful_overlap": None,
                "nontarget_useful_overlap_frac": None,
                "structural_distance": None,
                "jaccard_similarity": None,
                "nontarget_jaccard": None,
                "exact_recipe_overlap": None,
                "exact_recipe_overlap_frac": None,
            }
        )
    else:
        cand_graph = cand_info["graph"]
        cm = dag_metrics(puzzle, cand_graph)
        ov = overlap_metrics(puzzle, inc_graph, cand_graph)

        t0 = process_time()
        cand_phys, winner, errors = compile_candidate_strict(puzzle, inc_program, cand_graph)
        compile_cpu = process_time() - t0

        cand_dag = cm["dag_cost"]
        rec.update(
            {
                "candidate_found": True,
                "candidate_hash": cand_info["candidate_hash"],
                "candidate_dag_cost": cand_dag,
                "structural_gap": cand_dag - inc_dag,
                "candidate_physical_length": cand_phys,
                "physical_gap": (cand_phys - inc_phys) if cand_phys is not None else None,
                "spill_overhead": (cand_phys - cand_dag) if cand_phys is not None else None,
                "scheduler_winner": winner,
                "scheduler_errors": errors,
                "compile_cpu_s": round(compile_cpu, 4),
                "candidate_depth": cm["depth"],
                "candidate_shared_hubs": cm["shared_hubs"],
                "candidate_private_producers": cm["private_producers"],
                "candidate_toolkit_cost": cm["toolkit_cost"],
                "candidate_op_counts": cm["op_counts"],
                **ov,
            }
        )

    if extra:
        rec.update(extra)
    return rec


def bucket_stats(values: list[int | None]) -> dict[str, Any]:
    """Compute distribution stats and required gap buckets (<=0, +1..+3, +4..+10, >+10)."""
    total = len(values)
    valid = [v for v in values if v is not None]
    missing = total - len(valid)
    b_le0 = sum(1 for v in valid if v <= 0)
    b_1_3 = sum(1 for v in valid if 1 <= v <= 3)
    b_4_10 = sum(1 for v in valid if 4 <= v <= 10)
    b_gt10 = sum(1 for v in valid if v > 10)

    def pct(c: int, denom: int) -> float:
        return round(100.0 * c / denom, 2) if denom > 0 else 0.0

    return {
        "count_total": total,
        "count_valid": len(valid),
        "count_null": missing,
        "min": min(valid) if valid else None,
        "median": round(float(statistics.median(valid)), 2) if valid else None,
        "mean": round(float(statistics.mean(valid)), 2) if valid else None,
        "max": max(valid) if valid else None,
        "buckets_count": {
            "<=0": b_le0,
            "+1..+3": b_1_3,
            "+4..+10": b_4_10,
            ">+10": b_gt10,
        },
        "buckets_pct_of_valid": {
            "<=0": pct(b_le0, len(valid)),
            "+1..+3": pct(b_1_3, len(valid)),
            "+4..+10": pct(b_4_10, len(valid)),
            ">+10": pct(b_gt10, len(valid)),
        },
        "buckets_pct_of_total": {
            "<=0": pct(b_le0, total),
            "+1..+3": pct(b_1_3, total),
            "+4..+10": pct(b_4_10, total),
            ">+10": pct(b_gt10, total),
        },
    }


def summarize_group(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize a list of gap records."""
    if not rows:
        return {"count": 0}
    d_gaps = [r["structural_gap"] for r in rows]
    l_gaps = [r["physical_gap"] for r in rows]
    spills = [r["spill_overhead"] for r in rows if r["spill_overhead"] is not None]
    ov_fracs = [r["useful_overlap_frac"] for r in rows if r["useful_overlap_frac"] is not None]
    nt_ov_fracs = [
        r["nontarget_useful_overlap_frac"]
        for r in rows
        if r["nontarget_useful_overlap_frac"] is not None
    ]
    jaccards = [r["jaccard_similarity"] for r in rows if r["jaccard_similarity"] is not None]
    exact_fracs = [
        r["exact_recipe_overlap_frac"]
        for r in rows
        if r["exact_recipe_overlap_frac"] is not None
    ]
    inc_depths = [r["incumbent_depth"] for r in rows]
    cand_depths = [r["candidate_depth"] for r in rows if r["candidate_depth"] is not None]
    inc_hubs = [r["incumbent_shared_hubs"] for r in rows]
    cand_hubs = [r["candidate_shared_hubs"] for r in rows if r["candidate_shared_hubs"] is not None]
    inc_tk = [r["incumbent_toolkit_cost"] for r in rows]
    cand_tk = [r["candidate_toolkit_cost"] for r in rows if r["candidate_toolkit_cost"] is not None]

    # Relative gap ratio D_cand / D_inc
    ratios = [
        r["candidate_dag_cost"] / r["incumbent_dag_cost"]
        for r in rows
        if r["candidate_dag_cost"] is not None and r["incumbent_dag_cost"] > 0
    ]

    return {
        "count": len(rows),
        "structural_gap": bucket_stats(d_gaps),
        "physical_gap": bucket_stats(l_gaps),
        "median_dag_ratio": round(float(statistics.median(ratios)), 3) if ratios else None,
        "mean_spill_overhead": round(float(statistics.mean(spills)), 2) if spills else None,
        "max_spill_overhead": max(spills) if spills else None,
        "nonzero_spill_count": sum(1 for s in spills if s > 0),
        "mean_useful_overlap_frac": round(float(statistics.mean(ov_fracs)), 4) if ov_fracs else None,
        "mean_nontarget_overlap_frac": round(float(statistics.mean(nt_ov_fracs)), 4) if nt_ov_fracs else None,
        "mean_jaccard": round(float(statistics.mean(jaccards)), 4) if jaccards else None,
        "mean_exact_recipe_overlap_frac": round(float(statistics.mean(exact_fracs)), 4) if exact_fracs else None,
        "mean_incumbent_depth": round(float(statistics.mean(inc_depths)), 2),
        "mean_candidate_depth": round(float(statistics.mean(cand_depths)), 2) if cand_depths else None,
        "mean_incumbent_shared_hubs": round(float(statistics.mean(inc_hubs)), 2),
        "mean_candidate_shared_hubs": round(float(statistics.mean(cand_hubs)), 2) if cand_hubs else None,
        "mean_incumbent_toolkit_cost": round(float(statistics.mean(inc_tk)), 2),
        "mean_candidate_toolkit_cost": round(float(statistics.mean(cand_tk)), 2) if cand_tk else None,
    }


def load_scored_predictions() -> dict[str, dict[str, Any]]:
    preds: dict[str, dict[str, Any]] = {}
    pred_path = G11 / "classification" / "scored_predictions.csv"
    with pred_path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            preds[row["puzzle_id"]] = {
                "predicted_family": row["predicted_family"],
                "confidence": float(row["confidence"]),
                "probs": {
                    "independent": float(row["p_independent"]),
                    "shared": float(row["p_shared"]),
                    "mixed": float(row["p_mixed"]),
                    "multiplicative": float(row["p_multiplicative"]),
                    "tiny": float(row["p_tiny"]),
                },
            }
    return preds


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, Any]] = []

    # ------------------------------------------------------------------
    # COHORT 1: G11 E2 Benchmark (20 cases)
    # ------------------------------------------------------------------
    print("=== COHORT 1: G11 E2 BENCHMARK (20 CASES) ===", flush=True)
    bench_dir = G11 / "benchmarks"
    e2_manifest = json.loads((bench_dir / "e2_benchmark_manifest.json").read_text())
    e2_inputs = json.loads((bench_dir / e2_manifest["synthesizer_inputs_path"]).read_text())
    e2_witnesses = json.loads((bench_dir / e2_manifest["witnesses_path"]).read_text())

    for case in e2_manifest["cases"]:
        pid = case["puzzle_id"]
        fam = case["family"]
        split = case["split"]
        inp = e2_inputs[pid]
        puzzle = Puzzle(
            id=pid,
            starting_values=inp["starting_values"],
            targets=inp["targets"],
            value_limit=inp["value_limit"],
            registers=inp["registers"],
        )
        inc_prog = inp["incumbent_longer"]
        inc_graph = extract_live_dag(puzzle, inc_prog)
        inc_m = dag_metrics(puzzle, inc_graph)

        wit_prog = e2_witnesses[pid]["witness_shorter"]
        wit_graph = extract_live_dag(puzzle, wit_prog)
        wit_m = dag_metrics(puzzle, wit_graph)

        a2_cands, a2_cpu, a3_cands, a3_cpu = run_g11_synthesizers(
            puzzle, fam, confidence=1.0, budget_s=0.4
        )
        best_a2 = select_best_candidate(puzzle, a2_cands)
        best_a3 = select_best_candidate(puzzle, a3_cands)
        best_both = select_best_candidate(puzzle, a2_cands + a3_cands)

        for method, cand, cpu in (
            ("A2_macro", best_a2, a2_cpu),
            ("A3_bidirectional", best_a3, a3_cpu),
            ("best_A2_A3", best_both, a2_cpu + a3_cpu),
        ):
            extra: dict[str, Any] = {
                "split": split,
                "witness_dag_cost": wit_m["dag_cost"],
                "witness_physical_length": len(wit_prog),
            }
            if cand is not None:
                ov_w = overlap_metrics(puzzle, wit_graph, cand["graph"])
                extra["gap_to_witness_dag"] = cand["dag_cost"] - wit_m["dag_cost"]
                extra["witness_nontarget_overlap_frac"] = ov_w["nontarget_useful_overlap_frac"]
            else:
                extra["gap_to_witness_dag"] = None
                extra["witness_nontarget_overlap_frac"] = None

            rec = build_record(
                cohort="cohort1_e2",
                puzzle=puzzle,
                family=fam,
                method=method,
                inc_program=inc_prog,
                inc_graph=inc_graph,
                inc_metrics=inc_m,
                cand_info=cand,
                synth_cpu_s=cpu,
                extra=extra,
            )
            if rec["candidate_physical_length"] is not None:
                rec["gap_to_witness_phys"] = rec["candidate_physical_length"] - len(wit_prog)
            else:
                rec["gap_to_witness_phys"] = None
            records.append(rec)

        r_b = records[-1]
        print(
            f"  [C1] {pid} ({fam:14s}) inc={len(inc_prog):4d} wit={len(wit_prog):3d} | "
            f"best_D={r_b['candidate_dag_cost']} (dD={r_b['structural_gap']:+d}, vs_wit={r_b['gap_to_witness_dag']:+d}) "
            f"best_L={r_b['candidate_physical_length']} (dL={r_b['physical_gap']})",
            flush=True,
        )

    # ------------------------------------------------------------------
    # COHORT 2: G9-improved & Optimized Practice Frontier (10 puzzles)
    # ------------------------------------------------------------------
    print("\n=== COHORT 2: OPTIMIZED PRACTICE FRONTIER (10 PUZZLES) ===", flush=True)
    practice_puzzles_path = ROOT / "practice_puzzles.csv"
    practice_portfolio_path = G11 / "portfolios" / "practice.csv"
    p_rows = {r["id"]: r for r in csv.DictReader(practice_puzzles_path.open(encoding="utf-8"))}
    p_progs = {
        r["id"]: json.loads(r["program"])
        for r in csv.DictReader(practice_portfolio_path.open(encoding="utf-8"))
    }

    for pid in COHORT2_PRACTICE_IDS:
        row = p_rows[pid]
        fam = row["family"]
        puzzle = Puzzle.from_dict(row)
        inc_prog = p_progs[pid]
        inc_graph = extract_live_dag(puzzle, inc_prog)
        inc_m = dag_metrics(puzzle, inc_graph)

        a2_cands, a2_cpu, a3_cands, a3_cpu = run_g11_synthesizers(
            puzzle, fam, confidence=1.0, budget_s=0.4
        )
        best_a2 = select_best_candidate(puzzle, a2_cands)
        best_a3 = select_best_candidate(puzzle, a3_cands)
        best_both = select_best_candidate(puzzle, a2_cands + a3_cands)

        for method, cand, cpu in (
            ("A2_macro", best_a2, a2_cpu),
            ("A3_bidirectional", best_a3, a3_cpu),
            ("best_A2_A3", best_both, a2_cpu + a3_cpu),
        ):
            rec = build_record(
                cohort="cohort2_practice_frontier",
                puzzle=puzzle,
                family=fam,
                method=method,
                inc_program=inc_prog,
                inc_graph=inc_graph,
                inc_metrics=inc_m,
                cand_info=cand,
                synth_cpu_s=cpu,
                extra={
                    "design_tier": row["design_tier"],
                    "g9_improved": pid in ("practice_0143", "practice_0087"),
                },
            )
            records.append(rec)

        r_b = records[-1]
        print(
            f"  [C2] {pid} ({fam:14s}/{row['design_tier']:6s}) inc_D={inc_m['dag_cost']:3d} inc_L={len(inc_prog):3d} | "
            f"best_D={r_b['candidate_dag_cost']} (dD={r_b['structural_gap']:+d}) "
            f"best_L={r_b['candidate_physical_length']} (dL={r_b['physical_gap']}) "
            f"nt_ov={r_b['nontarget_useful_overlap_frac']}",
            flush=True,
        )

    # ------------------------------------------------------------------
    # COHORT 3: Scored Eligible Stratified Pilot (18 puzzles)
    # ------------------------------------------------------------------
    print("\n=== COHORT 3: SCORED ELIGIBLE STRATIFIED PILOT (18 PUZZLES) ===", flush=True)
    scored_puzzles_path = (
        ROOT / "experiments" / "research_coordination" / "runs" / "cycle_43zo97pl" / "scored_eligible_puzzles.csv"
    )
    scored_baseline_path = G11 / "portfolios" / "scored.csv"
    s_puzzles = {
        r["id"]: Puzzle.from_dict(r)
        for r in csv.DictReader(scored_puzzles_path.open(encoding="utf-8"))
    }
    s_progs = {
        r["id"]: json.loads(r["program"])
        for r in csv.DictReader(scored_baseline_path.open(encoding="utf-8"))
    }
    preds = load_scored_predictions()

    # Read exact 18 stratified pilot IDs from e3_scored_results.jsonl (method == G11_macro+bidir+M2)
    e3_path = bench_dir / "e3_scored_results.jsonl"
    pilot_ids: list[str] = []
    seen_s: set[str] = set()
    for line in e3_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        if obj.get("method") == "G11_macro+bidir+M2" and obj["puzzle_id"] not in seen_s:
            seen_s.add(obj["puzzle_id"])
            pilot_ids.append(obj["puzzle_id"])

    assert len(pilot_ids) == 18, f"Expected 18 stratified scored pilot IDs, got {len(pilot_ids)}"
    audit_provenance(pilot_ids)

    for pid in pilot_ids:
        puzzle = s_puzzles[pid]
        inc_prog = s_progs[pid]
        pr = preds[pid]
        fam = pr["predicted_family"]
        inc_graph = extract_live_dag(puzzle, inc_prog)
        inc_m = dag_metrics(puzzle, inc_graph)

        a2_cands, a2_cpu, a3_cands, a3_cpu = run_g11_synthesizers(
            puzzle,
            fam,
            family_probs=pr["probs"],
            confidence=pr["confidence"],
            budget_s=0.4,
        )
        best_a2 = select_best_candidate(puzzle, a2_cands)
        best_a3 = select_best_candidate(puzzle, a3_cands)
        best_both = select_best_candidate(puzzle, a2_cands + a3_cands)

        for method, cand, cpu in (
            ("A2_macro", best_a2, a2_cpu),
            ("A3_bidirectional", best_a3, a3_cpu),
            ("best_A2_A3", best_both, a2_cpu + a3_cpu),
        ):
            rec = build_record(
                cohort="cohort3_scored_pilot",
                puzzle=puzzle,
                family=fam,
                method=method,
                inc_program=inc_prog,
                inc_graph=inc_graph,
                inc_metrics=inc_m,
                cand_info=cand,
                synth_cpu_s=cpu,
                extra={
                    "predicted_confidence": round(pr["confidence"], 4),
                    "uncertain_multistrategy": pr["confidence"] < 0.70,
                },
            )
            records.append(rec)

        r_b = records[-1]
        print(
            f"  [C3] {pid} ({fam:14s} c={pr['confidence']:.2f}) inc_D={inc_m['dag_cost']:3d} inc_L={len(inc_prog):3d} | "
            f"best_D={r_b['candidate_dag_cost']} (dD={r_b['structural_gap']:+d}) "
            f"best_L={r_b['candidate_physical_length']} (dL={r_b['physical_gap']}) "
            f"nt_ov={r_b['nontarget_useful_overlap_frac']}",
            flush=True,
        )

    # ------------------------------------------------------------------
    # Save gap_analysis_records.jsonl
    # ------------------------------------------------------------------
    records_path = OUT_DIR / "gap_analysis_records.jsonl"
    with records_path.open("w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")

    # ------------------------------------------------------------------
    # Build gap_summary.json
    # ------------------------------------------------------------------
    cohorts = ["cohort1_e2", "cohort2_practice_frontier", "cohort3_scored_pilot"]
    methods = ["A2_macro", "A3_bidirectional", "best_A2_A3"]
    families = ["independent", "shared", "mixed", "multiplicative", "tiny"]

    summary: dict[str, Any] = {
        "experiment": "G12_E1_frontier_gap_analysis",
        "budget_per_synthesizer_s": 0.4,
        "total_records": len(records),
        "puzzles_by_cohort": {
            "cohort1_e2": 20,
            "cohort2_practice_frontier": len(COHORT2_PRACTICE_IDS),
            "cohort3_scored_pilot": len(pilot_ids),
        },
        "by_cohort": {},
        "by_cohort_and_method": {},
        "by_cohort_and_family_best": {},
        "by_method_frontier_only": {},
        "by_family_frontier_only_best": {},
        "cohort1_e2_vs_witness_best": {},
        "inputs_sha256": {
            "e2_benchmark_manifest.json": sha256_file(bench_dir / "e2_benchmark_manifest.json"),
            "practice.csv": sha256_file(practice_portfolio_path),
            "scored.csv": sha256_file(scored_baseline_path),
            "e3_scored_results.jsonl": sha256_file(e3_path),
        },
        "records_sha256": sha256_file(records_path),
    }

    for coh in cohorts:
        c_best = [r for r in records if r["cohort"] == coh and r["method"] == "best_A2_A3"]
        summary["by_cohort"][coh] = summarize_group(c_best)
        summary["by_cohort_and_method"][coh] = {}
        for m in methods:
            cm_rows = [r for r in records if r["cohort"] == coh and r["method"] == m]
            summary["by_cohort_and_method"][coh][m] = summarize_group(cm_rows)
        summary["by_cohort_and_family_best"][coh] = {}
        for fam in families:
            cf_rows = [
                r
                for r in records
                if r["cohort"] == coh and r["method"] == "best_A2_A3" and r["family"] == fam
            ]
            if cf_rows:
                summary["by_cohort_and_family_best"][coh][fam] = summarize_group(cf_rows)

    # Combined frontier cohorts (Cohort 2 + Cohort 3 = 28 optimized frontier puzzles)
    frontier_cohorts = {"cohort2_practice_frontier", "cohort3_scored_pilot"}
    for m in methods:
        fm_rows = [r for r in records if r["cohort"] in frontier_cohorts and r["method"] == m]
        summary["by_method_frontier_only"][m] = summarize_group(fm_rows)
    for fam in families:
        ff_rows = [
            r
            for r in records
            if r["cohort"] in frontier_cohorts
            and r["method"] == "best_A2_A3"
            and r["family"] == fam
        ]
        if ff_rows:
            summary["by_family_frontier_only_best"][fam] = summarize_group(ff_rows)

    # Cohort 1 gap against E2 witness (frontier)
    c1_best = [r for r in records if r["cohort"] == "cohort1_e2" and r["method"] == "best_A2_A3"]
    summary["cohort1_e2_vs_witness_best"] = {
        "structural_gap_to_witness": bucket_stats([r["gap_to_witness_dag"] for r in c1_best]),
        "physical_gap_to_witness": bucket_stats([r["gap_to_witness_phys"] for r in c1_best]),
        "mean_witness_nontarget_overlap_frac": round(
            float(
                statistics.mean(
                    r["witness_nontarget_overlap_frac"]
                    for r in c1_best
                    if r["witness_nontarget_overlap_frac"] is not None
                )
            ),
            4,
        ),
    }

    summary_path = OUT_DIR / "gap_summary.json"
    summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"\nSaved {records_path} ({len(records)} records)")
    print(f"Saved {summary_path}")


if __name__ == "__main__":
    main()

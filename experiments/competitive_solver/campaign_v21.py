"""Competitive Solver v2.1 — Contract Selection & Budget Scaling Campaign Runner.

Stages:
  - e1: Ranking Pilot (R0–R4 comparable cohort @ T0=0.25s, <= 150s CPU)
  - e2: Coverage Scaling (progressive unique contracts @ T0=0.25s, <= 550s CPU)
  - e3: Budget Scaling (frozen cohort across T0/T1/T2/T3, <= 300s CPU)
  - e4: M2 Integration, Portfolio Consolidation, A5 Independent Validation,
        summary.json & manifest.json (<= 100s CPU)

Supports stage-by-stage execution and lossless resumption from JSONL logs.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from experiments.competitive_solver.v21_contracts import (
    RUNS,
    V1_PORTFOLIOS,
    V21_RUN,
    sha256_file,
)
from experiments.competitive_solver.v21_controller import (
    BUDGET_TIERS,
    GLOBAL_CPU_CAP_S,
    STAGE_CPU_CAPS_S,
    SearchBudgetController,
    cpu_now,
    select_promotion_cohort,
)
from experiments.competitive_solver.v21_ranking import RANKING_METHODS
from experiments.competitive_solver.v21_validator import audit_campaign_v21


def _load_stage_cpu_tracker(out_dir: Path) -> dict[str, float]:
    p = out_dir / "search/stage_cpu.json"
    if p.exists():
        return json.loads(p.read_text())
    # Initialize with E0 CPU from coverage_report.json + comparisons.json
    cov = json.loads((out_dir / "contracts/coverage_report.json").read_text())
    comp = json.loads((out_dir / "ranking/comparisons.json").read_text())
    e0_cpu = round(float(cov["cpu_seconds"]) + float(comp["cpu_seconds"]), 4)
    tracker = {"E0": e0_cpu, "E1": 0.0, "E2": 0.0, "E3": 0.0, "E4": 0.0}
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(tracker, indent=2) + "\n")
    return tracker


def _save_stage_cpu_tracker(out_dir: Path, tracker: dict[str, float]) -> None:
    p = out_dir / "search/stage_cpu.json"
    p.write_text(json.dumps(tracker, indent=2) + "\n")


def run_e1_ranking_pilot(
    out_dir: Path = V21_RUN,
    *,
    per_ranking_quota: int = 240,
    stage_cpu_cap_s: float = STAGE_CPU_CAPS_S["E1"],
) -> dict[str, Any]:
    """E1 — Comparable Ranking Pilot across R0–R4 at T0 (0.25s) without duplicate runs."""
    tracker = _load_stage_cpu_tracker(out_dir)
    prior_cpu = sum(tracker.values())
    ctrl = SearchBudgetController(out_dir, prior_cpu_s=prior_cpu)

    t0 = cpu_now()
    # Select top `per_ranking_quota` stratified contracts per ranking method
    cohort_by_method: dict[str, list[str]] = {}
    cid_to_methods: dict[str, list[str]] = defaultdict(list)

    for m in RANKING_METHODS:
        # Exclude already certified v2 UNSAT from quota so pilot tests live search space,
        # OR include them fairly and attribute cached proofs? Including all bank contracts
        # fairly measures each ranking's true hit rate including avoiding trivial UNSAT!
        chosen = ctrl.stratified_orders[m][:per_ranking_quota]
        cohort_by_method[m] = chosen
        for cid in chosen:
            cid_to_methods[cid].append(m)
            ctrl.attribute_contract(cid, m)

    # Interleave across methods so if CPU cap hits, all 5 methods have equal sample size
    interleaved: list[str] = []
    seen_q: set[str] = set()
    for pos in range(per_ranking_quota):
        for m in RANKING_METHODS:
            cid = cohort_by_method[m][pos]
            if cid not in seen_q:
                seen_q.add(cid)
                interleaved.append(cid)

    evaluated_this_stage = 0
    for cid in interleaved:
        elapsed = cpu_now() - t0
        if elapsed >= stage_cpu_cap_s or ctrl.remaining_global_cpu() <= 20.0:
            break
        ctrl.evaluate_contract(
            cid,
            "T0",
            stage="E1_pilot",
            ranking_methods=cid_to_methods[cid],
        )
        evaluated_this_stage += 1

    ctrl.save_attributions()
    stage_cpu = round(cpu_now() - t0, 4)
    tracker["E1"] = round(tracker.get("E1", 0.0) + stage_cpu, 4)
    _save_stage_cpu_tracker(out_dir, tracker)

    # Build fair per-ranking comparison table using ONLY contracts evaluated in E1
    per_method_summary: dict[str, dict[str, Any]] = {}
    for m in RANKING_METHODS:
        selected_cids = [
            cid for cid in cohort_by_method[m] if (cid, "T0") in ctrl.eval_cache
        ]
        statuses = Counter()
        proof_scopes = Counter()
        puzzles_hit = set()
        struct_saved = 0
        phys_saved = 0
        new_prods = 0
        lb_tight = 0
        cpu_sum = 0.0
        cached_v2 = 0
        for cid in selected_cids:
            r = ctrl.eval_cache[(cid, "T0")]
            statuses[r["solver_status"]] += 1
            proof_scopes[r["proof_scope"]] += 1
            puzzles_hit.add(r["puzzle_id"])
            struct_saved += int(r["structural_delta"])
            phys_saved += int(r["physical_delta"])
            new_prods += int(r["new_producers_selected"])
            if r.get("lb_tightened"):
                lb_tight += 1
            cpu_sum += float(r["cpu_seconds"])
            if r.get("cached_from_v2"):
                cached_v2 += 1

        # Unique contribution (contracts selected ONLY by this method in E1)
        unique_only = sum(
            1 for cid in selected_cids if len(cid_to_methods[cid]) == 1
        )
        per_method_summary[m] = {
            "cohort_evaluated": len(selected_cids),
            "unique_only_contracts": unique_only,
            "unique_puzzles": len(puzzles_hit),
            "cached_v2_unsat": cached_v2,
            "status_counts": dict(statuses),
            "proof_scope_counts": dict(proof_scopes),
            "lb_tightened_count": lb_tight,
            "structural_saved": struct_saved,
            "physical_saved": phys_saved,
            "new_producers_selected": new_prods,
            "attributed_cpu_seconds": round(cpu_sum, 4),
        }

    e1_report = {
        "stage": "E1_pilot",
        "budget_tier": "T0",
        "per_ranking_quota": per_ranking_quota,
        "unique_contracts_in_pilot_union": len(interleaved),
        "unique_contracts_evaluated": evaluated_this_stage,
        "stage_cpu_seconds": stage_cpu,
        "by_ranking": per_method_summary,
    }
    (out_dir / "ranking/e1_pilot_summary.json").write_text(
        json.dumps(e1_report, indent=2) + "\n"
    )
    print(
        f"[E1 Pilot] evaluated={evaluated_this_stage}/{len(interleaved)} unique contracts | "
        f"cpu={stage_cpu:.2f}s | total_phys_saved={sum(len(v) for v in ctrl.baseline_programs.values()) - sum(len(v) for v in ctrl.portfolio.programs.values())}",
        flush=True,
    )
    return e1_report


def run_e2_coverage_scaling(
    out_dir: Path = V21_RUN,
    *,
    max_unique_target: int = 10000,
    stage_cpu_cap_s: float = STAGE_CPU_CAPS_S["E2"],
) -> dict[str, Any]:
    """E2 — Progressive Coverage Scaling across all 97 puzzles at T0 (0.25s)."""
    tracker = _load_stage_cpu_tracker(out_dir)
    prior_cpu = sum(tracker.values())
    ctrl = SearchBudgetController(out_dir, prior_cpu_s=prior_cpu)

    t0 = cpu_now()
    # Multi-policy round-robin across R1, R2, R3, R4, R0 (stratified across all puzzles)
    # so we maximize diversity AND maintain stratification across all 96/97 puzzles.
    policy_cycle = ("R3", "R2", "R4", "R1", "R0")
    ptrs = {m: 0 for m in policy_cycle}
    orders = {m: ctrl.stratified_orders[m] for m in policy_cycle}

    baseline_total_phys = sum(len(p) for p in ctrl.baseline_programs.values())
    milestones = {1000, 2000, 3000, 4000, 5000, 7500, 10000}
    curve_points: list[dict[str, Any]] = []

    def _snapshot(label: str) -> dict[str, Any]:
        cur_phys = sum(len(p) for p in ctrl.portfolio.programs.values())
        unique_eval = len(ctrl.latest_by_cid)
        puzzles_cov = len({r["puzzle_id"] for r in ctrl.latest_by_cid.values()})
        statuses = Counter(r["solver_status"] for r in ctrl.latest_by_cid.values())
        return {
            "label": label,
            "unique_contracts_evaluated": unique_eval,
            "coverage_pct": round(100.0 * unique_eval / max(1, len(ctrl.bank)), 2),
            "puzzles_covered": puzzles_cov,
            "best_physical_cost": cur_phys,
            "physical_saved": baseline_total_phys - cur_phys,
            "cumulative_cpu_seconds": round(prior_cpu + (cpu_now() - t0), 3),
            "e2_cpu_seconds": round(cpu_now() - t0, 3),
            "status_counts": dict(statuses),
        }

    curve_points.append(_snapshot("E2_start"))
    recorded_milestones: set[int] = set()
    e2_new_evals = 0

    while len(ctrl.latest_by_cid) < min(max_unique_target, len(ctrl.bank)):
        elapsed = cpu_now() - t0
        if elapsed >= stage_cpu_cap_s or ctrl.remaining_global_cpu() <= 350.0:
            break
        progressed = False
        for m in policy_cycle:
            elapsed = cpu_now() - t0
            if elapsed >= stage_cpu_cap_s or ctrl.remaining_global_cpu() <= 350.0:
                break
            if len(ctrl.latest_by_cid) >= min(max_unique_target, len(ctrl.bank)):
                break
            ord_m = orders[m]
            while ptrs[m] < len(ord_m):
                cid = ord_m[ptrs[m]]
                ptrs[m] += 1
                ctrl.attribute_contract(cid, m)
                if (cid, "T0") not in ctrl.eval_cache and cid not in ctrl.latest_by_cid:
                    ctrl.evaluate_contract(cid, "T0", stage="E2_coverage", ranking_methods=[m])
                    e2_new_evals += 1
                    progressed = True
                    n_u = len(ctrl.latest_by_cid)
                    if n_u in milestones and n_u not in recorded_milestones:
                        recorded_milestones.add(n_u)
                        snap = _snapshot(f"milestone_{n_u}")
                        curve_points.append(snap)
                        print(
                            f"[E2 Coverage] N={n_u} ({snap['coverage_pct']}%) | "
                            f"puzzles={snap['puzzles_covered']}/97 | "
                            f"phys={snap['best_physical_cost']} (saved={snap['physical_saved']}) | "
                            f"e2_cpu={snap['e2_cpu_seconds']:.1f}s | statuses={snap['status_counts']}",
                            flush=True,
                        )
                    elif e2_new_evals % 500 == 0:
                        snap = _snapshot(f"step_{n_u}")
                        curve_points.append(snap)
                        print(
                            f"[E2 Coverage] N={n_u} ({snap['coverage_pct']}%) | "
                            f"e2_cpu={snap['e2_cpu_seconds']:.1f}s | phys_saved={snap['physical_saved']}",
                            flush=True,
                        )
                    break
        if not progressed:
            break

    ctrl.save_attributions()
    final_snap = _snapshot("E2_end")
    curve_points.append(final_snap)
    stage_cpu = round(cpu_now() - t0, 4)
    tracker["E2"] = round(tracker.get("E2", 0.0) + stage_cpu, 4)
    _save_stage_cpu_tracker(out_dir, tracker)

    cov_dir = out_dir / "coverage"
    cov_dir.mkdir(parents=True, exist_ok=True)
    e2_report = {
        "stage": "E2_coverage",
        "budget_tier": "T0",
        "e2_new_unique_evaluated": e2_new_evals,
        "total_unique_evaluated": final_snap["unique_contracts_evaluated"],
        "coverage_pct": final_snap["coverage_pct"],
        "puzzles_covered": final_snap["puzzles_covered"],
        "stage_cpu_seconds": stage_cpu,
        "physical_saved": final_snap["physical_saved"],
        "milestones_reached": sorted(recorded_milestones),
        "curve": curve_points,
    }
    (cov_dir / "e2_coverage_scaling.json").write_text(json.dumps(e2_report, indent=2) + "\n")
    print(
        f"[E2 Complete] total_unique={final_snap['unique_contracts_evaluated']}/{len(ctrl.bank)} "
        f"({final_snap['coverage_pct']}%) | puzzles={final_snap['puzzles_covered']}/97 | "
        f"cpu={stage_cpu:.2f}s | phys_saved={final_snap['physical_saved']}",
        flush=True,
    )
    return e2_report


def run_e3_budget_scaling(
    out_dir: Path = V21_RUN,
    *,
    cohort_size: int = 36,
    stage_cpu_cap_s: float = STAGE_CPU_CAPS_S["E3"],
) -> dict[str, Any]:
    """E3 — Frozen Cohort Budget Scaling across T0 (0.25s), T1 (1s), T2 (5s), T3 (20s)."""
    tracker = _load_stage_cpu_tracker(out_dir)
    prior_cpu = sum(tracker.values())
    ctrl = SearchBudgetController(out_dir, prior_cpu_s=prior_cpu)

    t0 = cpu_now()
    bs_dir = out_dir / "budget_scaling"
    bs_dir.mkdir(parents=True, exist_ok=True)
    cohort_path = bs_dir / "frozen_cohort.json"

    if cohort_path.exists():
        cohort = json.loads(cohort_path.read_text())
    else:
        cohort = select_promotion_cohort(
            ctrl, target_size=cohort_size, exploration_frac=0.15, seed=ctrl.seed
        )
        cohort_path.write_text(json.dumps(cohort, indent=2) + "\n")

    # Progressive tier caps (never running all contracts at T3!)
    tier_limits = {
        "T0": len(cohort),
        "T1": min(len(cohort), 30),
        "T2": min(len(cohort), 18),
        "T3": min(len(cohort), 8),
    }

    tier_summaries: dict[str, dict[str, Any]] = {}
    transitions: list[dict[str, Any]] = []

    for tier in ("T0", "T1", "T2", "T3"):
        t_tier = cpu_now()
        limit = tier_limits[tier]
        statuses = Counter()
        proof_scopes = Counter()
        methods_used = Counter()
        resumed_count = 0
        restarted_count = 0
        lb_improved_vs_prev = 0
        new_sat = 0
        struct_saved = 0
        phys_saved = 0
        evaluated_in_tier = 0

        # Select top `limit` non-certified-UNSAT contracts from cohort for this tier
        tier_candidates = []
        for item in cohort:
            cid = item["contract_id"]
            prev = ctrl.latest_by_cid.get(cid)
            if (
                tier != "T0"
                and prev is not None
                and prev["solver_status"] == "UNSAT"
                and prev["proof_scope"].startswith("regional_exact_")
            ):
                continue
            tier_candidates.append(item)
            if len(tier_candidates) >= limit:
                break

        for item in tier_candidates:
            elapsed = cpu_now() - t0
            if elapsed >= stage_cpu_cap_s or ctrl.remaining_global_cpu() <= 60.0:
                break
            cid = item["contract_id"]
            prev_rec = ctrl.latest_by_cid.get(cid)
            prev_lb = int(prev_rec["lower_bound"]) if prev_rec else 0
            prev_st = prev_rec["solver_status"] if prev_rec else None

            rec = ctrl.evaluate_contract(cid, tier, stage="E3_budget_scaling")
            evaluated_in_tier += 1
            statuses[rec["solver_status"]] += 1
            proof_scopes[rec["proof_scope"]] += 1
            methods_used[rec["search_method"]] += 1
            if rec.get("resumed_from_checkpoint"):
                resumed_count += 1
            else:
                restarted_count += 1
            if tier != "T0" and int(rec["lower_bound"]) > prev_lb:
                lb_improved_vs_prev += 1
            if tier != "T0" and rec["solver_status"] == "SAT" and prev_st != "SAT":
                new_sat += 1
            struct_saved += int(rec["structural_delta"])
            phys_saved += int(rec["physical_delta"])

            transitions.append(
                {
                    "contract_id": cid,
                    "puzzle_id": rec["puzzle_id"],
                    "selection_reason": item["selection_reason"],
                    "tier": tier,
                    "budget_s": BUDGET_TIERS[tier],
                    "prev_status": prev_st,
                    "new_status": rec["solver_status"],
                    "proof_scope": rec["proof_scope"],
                    "search_method": rec["search_method"],
                    "resumed_from_checkpoint": rec["resumed_from_checkpoint"],
                    "prev_lb": prev_lb,
                    "new_lb": rec["lower_bound"],
                    "structural_delta": rec["structural_delta"],
                    "physical_delta": rec["physical_delta"],
                    "cpu_seconds": rec["cpu_seconds"],
                }
            )

        tier_cpu = round(cpu_now() - t_tier, 4)
        tier_summaries[tier] = {
            "budget_s": BUDGET_TIERS[tier],
            "planned_limit": limit,
            "evaluated": evaluated_in_tier,
            "resumed_from_checkpoint": resumed_count,
            "fresh_or_restarted": restarted_count,
            "status_counts": dict(statuses),
            "proof_scope_counts": dict(proof_scopes),
            "search_method_counts": dict(methods_used),
            "lb_improved_vs_prev_tier": lb_improved_vs_prev,
            "new_sat_vs_prev_tier": new_sat,
            "structural_saved": struct_saved,
            "physical_saved": phys_saved,
            "tier_cpu_seconds": tier_cpu,
        }
        print(
            f"[E3 {tier} ({BUDGET_TIERS[tier]}s)] eval={evaluated_in_tier}/{limit} | "
            f"resumed={resumed_count} | statuses={dict(statuses)} | "
            f"lb_up={lb_improved_vs_prev} | new_sat={new_sat} | cpu={tier_cpu:.2f}s",
            flush=True,
        )

    ctrl.save_attributions()
    stage_cpu = round(cpu_now() - t0, 4)
    tracker["E3"] = round(tracker.get("E3", 0.0) + stage_cpu, 4)
    _save_stage_cpu_tracker(out_dir, tracker)

    e3_report = {
        "stage": "E3_budget_scaling",
        "cohort_size": len(cohort),
        "cohort_puzzles": len({c["puzzle_id"] for c in cohort}),
        "cohort_random_exploration": sum(
            1 for c in cohort if c["selection_reason"] == "random_exploration"
        ),
        "stage_cpu_seconds": stage_cpu,
        "by_tier": tier_summaries,
        "transitions": transitions,
    }
    (bs_dir / "e3_budget_scaling.json").write_text(json.dumps(e3_report, indent=2) + "\n")
    return e3_report


def run_e4_consolidate_and_validate(out_dir: Path = V21_RUN) -> dict[str, Any]:
    """E4 + A5 — M2 Recombination, Portfolio Export, Independent Validation, Summary & Manifest."""
    tracker = _load_stage_cpu_tracker(out_dir)
    prior_cpu = sum(tracker.values())
    ctrl = SearchBudgetController(out_dir, prior_cpu_s=prior_cpu)

    t0 = cpu_now()
    # 1. Selective M2 recombination on any puzzles with collected SAT/novel candidates
    m2_summary = ctrl.run_m2_integration(max_cpu_s=40.0)

    # 2. Export final portfolios (preserving baseline as fallback, zero regressions)
    port_dir = out_dir / "portfolios"
    port_dir.mkdir(parents=True, exist_ok=True)
    out_scored = port_dir / "scored.csv"
    out_practice = port_dir / "practice.csv"
    with out_scored.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "program"])
        w.writerows(
            (pid, json.dumps(ctrl.portfolio.programs[pid], separators=(",", ":")))
            for pid in sorted(ctrl.puzzles)
        )
    baseline_practice_path = V1_PORTFOLIOS / "practice.csv"
    out_practice.write_bytes(baseline_practice_path.read_bytes())

    stage_cpu = round(cpu_now() - t0, 4)
    tracker["E4"] = round(tracker.get("E4", 0.0) + stage_cpu, 4)
    _save_stage_cpu_tracker(out_dir, tracker)

    # 3. Aggregate Section 17 metrics across the entire campaign
    all_evals = [
        json.loads(line)
        for line in (out_dir / "search/contract_evaluations.jsonl").open()
        if line.strip()
    ]
    unique_cids = {r["contract_id"] for r in all_evals}
    by_engine_status: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    by_family: dict[str, dict[str, Any]] = {}
    by_boundary: dict[str, dict[str, int]] = {}
    total_struct_saved = 0
    for r in all_evals:
        by_engine_status[r["search_method"]][r["solver_status"]] += 1
        bt = r["boundary_type"]
        bd = by_boundary.setdefault(bt, {"evaluations": 0, "SAT": 0, "UNSAT": 0, "UNKNOWN": 0, "TIME_LIMIT": 0})
        bd["evaluations"] += 1
        bd[r["solver_status"]] = bd.get(r["solver_status"], 0) + 1
        total_struct_saved += int(r["structural_delta"])

    for cid, r in ctrl.latest_by_cid.items():
        fam = ctrl.bank[cid]["predicted_family"]
        fd = by_family.setdefault(
            fam,
            {
                "unique_contracts_evaluated": 0,
                "puzzles": set(),
                "SAT": 0,
                "UNSAT": 0,
                "UNKNOWN": 0,
                "TIME_LIMIT": 0,
                "structural_saved": 0,
                "physical_saved": 0,
                "cpu_seconds": 0.0,
            },
        )
        fd["unique_contracts_evaluated"] += 1
        fd["puzzles"].add(r["puzzle_id"])
        fd[r["solver_status"]] = fd.get(r["solver_status"], 0) + 1
        fd["structural_saved"] += int(r["structural_delta"])
        fd["physical_saved"] += int(r["physical_delta"])
        fd["cpu_seconds"] += float(r["cpu_seconds_accumulated"])
    for fam, fd in by_family.items():
        fd["unique_puzzles"] = len(fd.pop("puzzles"))
        fd["cpu_seconds"] = round(fd["cpu_seconds"], 4)

    baseline_steps = sum(len(p) for p in ctrl.baseline_programs.values())
    final_steps = sum(len(p) for p in ctrl.portfolio.programs.values())
    phys_saved = baseline_steps - final_steps
    total_cpu = round(sum(tracker.values()), 4)
    eval_cpu = round(sum(float(r["cpu_seconds"]) for r in all_evals), 4)

    cov_report = json.loads((out_dir / "contracts/coverage_report.json").read_text())
    e1_report = json.loads((out_dir / "ranking/e1_pilot_summary.json").read_text())
    e2_report = json.loads((out_dir / "coverage/e2_coverage_scaling.json").read_text())
    e3_report = json.loads((out_dir / "budget_scaling/e3_budget_scaling.json").read_text())

    # 4. Run A5 Independent Validator
    a5_audit = audit_campaign_v21(out_dir, global_cpu_cap_s=GLOBAL_CPU_CAP_S)

    summary = {
        "campaign": "Competitive Solver v2.1 — Contract Selection & Budget Scaling",
        "scope": {
            "eligible_scored_puzzles": 97,
            "tkm2261_excluded": 36,
            "historical_scored_reference": 128182,
        },
        "cpu_accounting": {
            "global_cap_seconds": GLOBAL_CPU_CAP_S,
            "stage_caps_seconds": STAGE_CPU_CAPS_S,
            "by_stage_seconds": tracker,
            "total_cpu_seconds": total_cpu,
            "synthesis_eval_cpu_seconds": eval_cpu,
            "cpu_per_unique_contract_s": round(eval_cpu / max(1, len(unique_cids)), 5),
            "cpu_per_physical_improvement_s": round(total_cpu / phys_saved, 4) if phys_saved > 0 else None,
            "physical_saved_per_cpu_hour": round(phys_saved * 3600.0 / max(1e-6, total_cpu), 4),
        },
        "aggregate_metrics": {
            "contracts_enumerated_unions": cov_report["total_enumerated_unions"],
            "contracts_unique_in_bank": cov_report["total_contracts_in_bank"],
            "total_evaluation_runs": len(all_evals),
            "unique_contracts_evaluated": len(unique_cids),
            "coverage_pct_of_bank": round(
                100.0 * len(unique_cids) / max(1, cov_report["total_contracts_in_bank"]), 2
            ),
            "puzzles_covered": len({r["puzzle_id"] for r in ctrl.latest_by_cid.values()}),
            "structural_improvements_total": total_struct_saved,
            "physical_improvements_total": phys_saved,
            "m2_integration": m2_summary,
            "status_by_engine": {k: dict(v) for k, v in by_engine_status.items()},
            "by_boundary_type": by_boundary,
            "by_family": by_family,
        },
        "e1_ranking_pilot": e1_report,
        "e2_coverage_scaling": {
            k: v for k, v in e2_report.items() if k != "curve"
        },
        "e2_curve": e2_report["curve"],
        "e3_budget_scaling": {
            k: v for k, v in e3_report.items() if k != "transitions"
        },
        "portfolios": {
            "scored": {
                "valid": a5_audit["scored_portfolio_audit"]["valid"],
                "puzzle_count": a5_audit["scored_portfolio_audit"]["puzzle_count"],
                "steps": final_steps,
                "baseline_steps": baseline_steps,
                "saved": phys_saved,
                "regressions": a5_audit["scored_portfolio_audit"]["regression_count"],
                "sha256": a5_audit["scored_portfolio_audit"]["candidate_sha256"],
            },
            "practice": {
                "valid": a5_audit["practice_portfolio_audit"]["valid"],
                "puzzle_count": a5_audit["practice_portfolio_audit"]["puzzle_count"],
                "steps": a5_audit["practice_portfolio_audit"]["steps"],
                "sha256": a5_audit["practice_portfolio_audit"]["sha256"],
            },
        },
        "a5_independent_audit": {
            "valid": a5_audit["valid"],
            "errors": a5_audit["errors"],
            "warnings": a5_audit["warnings"],
        },
    }

    summary_path = out_dir / "summary.json"
    summary_path.write_text(json.dumps(summary, indent=2) + "\n")

    # Re-run A5 once summary.json exists so CPU cap check is included
    a5_audit = audit_campaign_v21(out_dir, global_cpu_cap_s=GLOBAL_CPU_CAP_S)

    # 5. Build SHA-256 manifest
    manifest_paths = [
        RUNS / "cycle_43zo97pl/scored_eligible_puzzles.csv",
        V1_PORTFOLIOS / "scored.csv",
        V1_PORTFOLIOS / "practice.csv",
        RUNS / "cycle_g11_macro01/classification/scored_predictions.csv",
        *sorted((ROOT / "experiments/competitive_solver").glob("v21_*.py")),
        ROOT / "experiments/competitive_solver/campaign_v21.py",
        ROOT / "experiments/competitive_solver/coupled_miner.py",
        ROOT / "experiments/competitive_solver/coupled_synthesizer.py",
        ROOT / "experiments/competitive_solver/boundary_optimizer.py",
        ROOT / "experiments/competitive_solver/coupled_integrator.py",
        out_dir / "protocol.md",
        out_dir / "agents/e0_audit.json",
        out_dir / "contracts/contract_bank.jsonl",
        out_dir / "contracts/coverage_report.json",
        out_dir / "ranking/scores.jsonl",
        out_dir / "ranking/comparisons.json",
        out_dir / "ranking/stability_report.json",
        out_dir / "ranking/e1_pilot_summary.json",
        out_dir / "search/contract_evaluations.jsonl",
        out_dir / "coverage/e2_coverage_scaling.json",
        out_dir / "budget_scaling/frozen_cohort.json",
        out_dir / "budget_scaling/e3_budget_scaling.json",
        out_dir / "validator/a5_audit_report.json",
        out_scored,
        out_practice,
        summary_path,
    ]
    manifest = {
        str(p.relative_to(ROOT)): sha256_file(p)
        for p in manifest_paths
        if p.exists()
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")

    print(
        f"[E4/A5 Complete] scored={final_steps}/97 (saved={phys_saved}) | "
        f"practice={a5_audit['practice_portfolio_audit']['steps']}/200 | "
        f"unique_eval={len(unique_cids)}/{cov_report['total_contracts_in_bank']} | "
        f"total_cpu={total_cpu:.2f}s | a5_valid={a5_audit['valid']}",
        flush=True,
    )
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Competitive Solver v2.1 Campaign Runner")
    parser.add_argument(
        "--stage",
        choices=("e1", "e2", "e3", "e4", "all"),
        default="all",
        help="Stage to run",
    )
    args = parser.parse_args()

    if args.stage in ("e1", "all"):
        run_e1_ranking_pilot()
    if args.stage in ("e2", "all"):
        run_e2_coverage_scaling()
    if args.stage in ("e3", "all"):
        run_e3_budget_scaling()
    if args.stage in ("e4", "all"):
        run_e4_consolidate_and_validate()


if __name__ == "__main__":
    main()

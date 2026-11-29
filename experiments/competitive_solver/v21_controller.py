"""Agent A3 (Search & Budget Controller) & Agent A4 (Evaluation & Physical Optimization)
for Competitive Solver v2.1.

Reuses Competitive Solver v2 engines without introducing any new arithmetic synthesizer:
  - `coupled_synthesizer.synthesize_coupled` (MITM + G9 exact C++ + beam)
  - `coupled_integrator.integrate_coupled_replacement` & `recombine_coupled_candidates` (M2)
  - `validator.validate_candidate` & `validator.validate_coupled`

Enforces:
  - Exact budget tiers: T0=0.25s, T1=1.0s, T2=5.0s, T3=20.0s
  - Global hard CPU cap (1200s) and per-stage caps
  - Strict deduplication cache & attribution across ranking policies
  - Real checkpoint tracking (never presenting a restart as a continuation)
  - Strict UNSAT proof_scope verification
  - Lossless JSONL logging and resumability
"""
from __future__ import annotations

import hashlib
import json
import resource
import sys
from collections import Counter, defaultdict
from pathlib import Path
from random import Random
from time import process_time
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from elf_calculator.constructors.elf_baselines import Puzzle
from experiments.competitive_solver.coupled_integrator import (
    integrate_coupled_replacement,
    recombine_coupled_candidates,
)
from experiments.competitive_solver.coupled_synthesizer import synthesize_coupled
from experiments.competitive_solver.portfolio import Portfolio
from experiments.competitive_solver.v21_contracts import (
    V21_RUN,
    load_eligible_scored_dataset,
    sha256_file,
)
from experiments.competitive_solver.v21_ranking import RANKING_METHODS
from experiments.competitive_solver.validator.validate_candidate import validate_candidate
from experiments.competitive_solver.validator.validate_coupled import (
    audit_coupled_replacement,
)

BUDGET_TIERS: dict[str, float] = {
    "T0": 0.25,
    "T1": 1.0,
    "T2": 5.0,
    "T3": 20.0,
}
TIER_ORDER: tuple[str, ...] = ("T0", "T1", "T2", "T3")
TIER_INDEX: dict[str, int] = {t: i for i, t in enumerate(TIER_ORDER)}

GLOBAL_CPU_CAP_S = 1200.0
STAGE_CPU_CAPS_S: dict[str, float] = {
    "E0": 100.0,
    "E1": 150.0,
    "E2": 550.0,
    "E3": 300.0,
    "E4": 100.0,
}

SYNTH_CODE_HASH = sha256_file(ROOT / "experiments/competitive_solver/coupled_synthesizer.py")


def cpu_now() -> float:
    c = resource.getrusage(resource.RUSAGE_CHILDREN)
    return process_time() + c.ru_utime + c.ru_stime


def classify_live_proof_scope(
    status: str, method_used: str, max_ops: int, min_lb: int
) -> tuple[str, str]:
    """Verify solver status epistemology for a live `synthesize_coupled` result."""
    if status == "SAT":
        return "SAT", "regional_sat"
    if status == "TIME_LIMIT":
        return "TIME_LIMIT", "incomplete_time_limit"
    if status == "UNKNOWN":
        return "UNKNOWN", "heuristic_exhausted"
    if status == "UNSAT":
        if method_used == "bound":
            return "UNSAT", "regional_exact_bound"
        if method_used == "mitm" and (max_ops - min_lb) <= 0:
            return "UNSAT", "regional_exact_forced_closure"
        if "exact" in method_used:
            return "UNSAT", "regional_exact_g9"
        # Heuristic exhaustion must NEVER be reported as UNSAT
        return "UNKNOWN", "reclassified_unverified_unsat"
    return "UNKNOWN", "unclassified"


class SearchBudgetController:
    """Deduplicating, checkpoint-aware, budget-enforcing search controller for v2.1."""

    def __init__(
        self,
        out_dir: Path = V21_RUN,
        *,
        seed: int = 20261129,
        global_cpu_cap_s: float = GLOBAL_CPU_CAP_S,
        prior_cpu_s: float = 0.0,
    ):
        self.out_dir = out_dir
        self.seed = seed
        self.global_cpu_cap_s = global_cpu_cap_s
        self.prior_cpu_s = prior_cpu_s
        self._session_t0 = cpu_now()

        self.search_dir = out_dir / "search"
        self.ckpt_dir = self.search_dir / "checkpoints"
        self.search_dir.mkdir(parents=True, exist_ok=True)
        self.ckpt_dir.mkdir(parents=True, exist_ok=True)
        self.eval_log_path = self.search_dir / "contract_evaluations.jsonl"
        self.attribution_path = self.search_dir / "ranking_attribution.json"
        self.improvements_path = out_dir / "portfolios/improvements.jsonl"
        self.improvements_path.parent.mkdir(parents=True, exist_ok=True)

        self.puzzles, self.baseline_programs, self.predictions = load_eligible_scored_dataset()
        self.portfolio = Portfolio(
            out_dir / "portfolios/versions",
            dict(self.baseline_programs),
            lambda pid, prog: validate_candidate(self.puzzles[pid], prog),
        )

        # Load frozen contract bank and ranking scores
        bank_path = out_dir / "contracts/contract_bank.jsonl"
        scores_path = out_dir / "ranking/scores.jsonl"
        self.bank: dict[str, dict[str, Any]] = {}
        for line in bank_path.open():
            if line.strip():
                row = json.loads(line)
                self.bank[row["contract_id"]] = row

        self.ranking_scores: dict[str, dict[str, float]] = {}
        self.stratified_ranks: dict[str, dict[str, int]] = {}
        self.stratified_orders: dict[str, list[str]] = {m: [] for m in RANKING_METHODS}
        rank_pairs: dict[str, list[tuple[int, str]]] = {m: [] for m in RANKING_METHODS}
        for line in scores_path.open():
            if line.strip():
                row = json.loads(line)
                cid = row["contract_id"]
                self.ranking_scores[cid] = row["scores"]
                self.stratified_ranks[cid] = row["stratified_ranks"]
                for m in RANKING_METHODS:
                    rank_pairs[m].append((row["stratified_ranks"][m], cid))
        for m in RANKING_METHODS:
            rank_pairs[m].sort()
            self.stratified_orders[m] = [cid for _, cid in rank_pairs[m]]

        # In-memory cache: (contract_id, budget_tier) -> eval record
        self.eval_cache: dict[tuple[str, str], dict[str, Any]] = {}
        # Best known record per contract_id across tiers
        self.latest_by_cid: dict[str, dict[str, Any]] = {}
        # Attribution: contract_id -> set of ranking methods that selected it
        self.attributions: dict[str, set[str]] = defaultdict(set)
        # Integrated candidate pool per puzzle for M2 recombination
        self.m2_pool: dict[str, list[dict[str, Any]]] = defaultdict(list)
        # Accumulated CPU per contract across tiers
        self.cpu_by_cid: dict[str, float] = defaultdict(float)

        self._load_existing_logs()

    def _load_existing_logs(self) -> None:
        """Resume losslessly from existing JSONL evaluation and attribution logs."""
        if self.eval_log_path.exists():
            for line in self.eval_log_path.open():
                if not line.strip():
                    continue
                rec = json.loads(line)
                cid = rec["contract_id"]
                tier = rec["budget_tier"]
                self.eval_cache[(cid, tier)] = rec
                self.cpu_by_cid[cid] = max(
                    self.cpu_by_cid[cid], float(rec.get("cpu_seconds_accumulated", rec["cpu_seconds"]))
                )
                prev = self.latest_by_cid.get(cid)
                if prev is None or TIER_INDEX.get(tier, -1) >= TIER_INDEX.get(prev["budget_tier"], -1):
                    self.latest_by_cid[cid] = rec
                for m in rec.get("ranking_methods", []):
                    self.attributions[cid].add(m)
        if self.attribution_path.exists():
            raw = json.loads(self.attribution_path.read_text())
            for cid, methods in raw.items():
                self.attributions[cid].update(methods)

    def save_attributions(self) -> None:
        serial = {cid: sorted(ms) for cid, ms in sorted(self.attributions.items())}
        self.attribution_path.write_text(json.dumps(serial, indent=2) + "\n")

    def total_cpu_used(self) -> float:
        return self.prior_cpu_s + (cpu_now() - self._session_t0)

    def remaining_global_cpu(self) -> float:
        return max(0.0, self.global_cpu_cap_s - self.total_cpu_used())

    def attribute_contract(self, contract_id: str, method: str) -> None:
        self.attributions[contract_id].add(method)

    def _save_checkpoint(self, contract_id: str, tier: str, ckpt: dict[str, Any]) -> str:
        payload = json.dumps(ckpt, sort_keys=True, separators=(",", ":"))
        ckpt_id = hashlib.sha256(f"{contract_id}:{tier}:{payload}".encode()).hexdigest()[:16]
        out = {
            "checkpoint_id": ckpt_id,
            "contract_id": contract_id,
            "budget_tier": tier,
            "code_hash": SYNTH_CODE_HASH,
            "checkpoint": ckpt,
        }
        (self.ckpt_dir / f"{ckpt_id}.json").write_text(json.dumps(out, indent=2) + "\n")
        return ckpt_id

    def _load_checkpoint(self, checkpoint_id: str | None) -> dict[str, Any] | None:
        if not checkpoint_id:
            return None
        p = self.ckpt_dir / f"{checkpoint_id}.json"
        if not p.exists():
            return None
        data = json.loads(p.read_text())
        if data.get("code_hash") != SYNTH_CODE_HASH:
            return None
        return data.get("checkpoint")

    def evaluate_contract(
        self,
        contract_id: str,
        budget_tier: str,
        *,
        stage: str,
        ranking_methods: list[str] | None = None,
        force_rerun: bool = False,
    ) -> dict[str, Any]:
        """Evaluate a contract at `budget_tier` without repeating identical or certified-UNSAT work."""
        if budget_tier not in BUDGET_TIERS:
            raise ValueError(f"Unknown budget tier: {budget_tier}")
        contract = self.bank[contract_id]
        if ranking_methods:
            for m in ranking_methods:
                self.attributions[contract_id].add(m)

        # 1. Exact cache hit at this tier
        if not force_rerun and (contract_id, budget_tier) in self.eval_cache:
            cached = dict(self.eval_cache[(contract_id, budget_tier)])
            cached["ranking_methods"] = sorted(self.attributions[contract_id])
            return cached

        # 2. Already certified UNSAT in v2 or an earlier tier -> reuse proof without wasting CPU
        prev = self.latest_by_cid.get(contract_id)
        if (
            not force_rerun
            and prev is not None
            and prev["solver_status"] == "UNSAT"
            and prev["proof_scope"].startswith("regional_exact_")
        ):
            reused = dict(prev)
            reused["ranking_methods"] = sorted(self.attributions[contract_id])
            return reused

        if not force_rerun and contract.get("v2_status") == "UNSAT" and str(
            contract.get("v2_proof_scope", "")
        ).startswith("regional_exact_"):
            min_lb = len(set(contract["outputs"]) - set(contract["inputs"]))
            rec = {
                "puzzle_id": contract["puzzle_id"],
                "contract_id": contract_id,
                "ranking_methods": sorted(self.attributions[contract_id]),
                "ranking_scores": self.ranking_scores.get(contract_id, {}),
                "union_size": contract["union_size"],
                "input_count": contract["input_count"],
                "output_count": contract["output_count"],
                "shared_producers": contract["shared_producers"],
                "private_producers": contract["private_producers"],
                "boundary_type": contract["boundary_type"],
                "search_method": "v2_cached_exact",
                "budget_tier": budget_tier,
                "budget_s": BUDGET_TIERS[budget_tier],
                "previous_budget_tier": "v2",
                "previous_budget_s": float(contract.get("v2_cpu_seconds", 0.0)),
                "resumed_from_checkpoint": False,
                "cached_from_v2": True,
                "solver_status": "UNSAT",
                "proof_scope": contract["v2_proof_scope"],
                "lower_bound": contract["original_union_cost"],
                "min_lb": min_lb,
                "lb_tightened": contract["original_union_cost"] > min_lb,
                "states_explored": 0,
                "structural_delta": 0,
                "physical_delta": 0,
                "new_producers_selected": 0,
                "cpu_seconds": 0.0,
                "cpu_seconds_accumulated": float(contract.get("v2_cpu_seconds", 0.0)),
                "checkpoint_id": None,
                "code_hash": SYNTH_CODE_HASH,
                "candidate_hash": None,
                "validation_status": "not_run",
                "stage": stage,
            }
            self._record_eval(rec)
            return rec

        # 3. Live execution using Competitive Solver v2's `synthesize_coupled`
        pid = contract["puzzle_id"]
        puzzle = self.puzzles[pid]
        cur_prog = self.portfolio.programs[pid]
        max_ops = int(contract["original_union_cost"]) - 1
        min_lb = len(set(contract["outputs"]) - set(contract["inputs"]))
        budget_s = min(BUDGET_TIERS[budget_tier], max(0.01, self.remaining_global_cpu()))

        # Check for real G9 checkpoint continuation from a previous tier
        prev_ckpt_id = prev.get("checkpoint_id") if prev else None
        loaded_ckpt = self._load_checkpoint(prev_ckpt_id)
        resumed = False
        if loaded_ckpt is not None:
            # Verify checkpoint contract compatibility before attempting resume
            resumed = True

        t_call = cpu_now()
        try:
            s_res = synthesize_coupled(
                contract["inputs"],
                contract["outputs"],
                puzzle.value_limit,
                max_ops=max_ops,
                budget_s=budget_s,
                mode="hybrid",
                seed=self.seed + TIER_INDEX[budget_tier] * 1009,
                checkpoint=loaded_ckpt,
            )
        except ValueError:
            # If checkpoint is incompatible, explicitly restart (NEVER claim resumed)
            resumed = False
            s_res = synthesize_coupled(
                contract["inputs"],
                contract["outputs"],
                puzzle.value_limit,
                max_ops=max_ops,
                budget_s=budget_s,
                mode="hybrid",
                seed=self.seed + TIER_INDEX[budget_tier] * 1009,
                checkpoint=None,
            )
        call_cpu = max(0.0, cpu_now() - t_call)

        norm_status, proof_scope = classify_live_proof_scope(
            s_res["status"], s_res.get("method_used", "hybrid"), max_ops, min_lb
        )
        out_ckpt_id: str | None = None
        if s_res.get("checkpoint") is not None:
            out_ckpt_id = self._save_checkpoint(contract_id, budget_tier, s_res["checkpoint"])

        structural_delta = 0
        physical_delta = 0
        new_producers_selected = 0
        candidate_hash: str | None = None
        validation_status = "not_run"

        # 4. If SAT, integrate, compile (S0/S1/S3/S4), and independently audit!
        if norm_status == "SAT":
            paths_to_try = s_res.get("all_paths") or (
                [s_res["path"]] if s_res.get("path") is not None else []
            )
            for path in paths_to_try[:3]:
                try:
                    integ = integrate_coupled_replacement(
                        puzzle,
                        cur_prog,
                        contract,
                        path,
                        s4_seconds=0.1,
                        include_program=True,
                        compile_on_tie=False,
                    )
                    self.m2_pool[pid].append(integ)
                    s_delta = int(integ["structural_saved"])
                    p_delta = int(integ["physical_saved"])
                    n_new = len(integ.get("new_producers") or ())

                    if s_delta > 0 or p_delta > 0:
                        audit_coupled_replacement(
                            puzzle, cur_prog, contract, path, integ.get("program")
                        )

                    if (
                        p_delta > physical_delta
                        or (p_delta == physical_delta and s_delta > structural_delta)
                        or candidate_hash is None
                    ):
                        structural_delta = max(structural_delta, s_delta)
                        physical_delta = max(physical_delta, p_delta)
                        new_producers_selected = max(new_producers_selected, n_new)
                        candidate_hash = integ.get("candidate_hash")
                        validation_status = str(integ.get("validation_status", "not_compiled"))

                    if integ.get("program") is not None and len(integ["program"]) < len(cur_prog):
                        validate_candidate(puzzle, integ["program"])
                        gain = len(cur_prog) - len(integ["program"])
                        accepted = self.portfolio.accept(
                            pid, integ["program"], f"v21_{stage}_{budget_tier}"
                        )
                        if accepted:
                            cur_prog = self.portfolio.programs[pid]
                            imp_rec = {
                                "puzzle_id": pid,
                                "contract_id": contract_id,
                                "stage": stage,
                                "budget_tier": budget_tier,
                                "ranking_methods": sorted(self.attributions[contract_id]),
                                "physical_before": integ["physical_before"],
                                "physical_after": len(cur_prog),
                                "score_gain": gain,
                                "structural_saved": s_delta,
                                "candidate_hash": integ["candidate_hash"],
                                "boundary_type": contract["boundary_type"],
                                "coupling_type": contract["coupling_type"],
                                "path": path,
                            }
                            with self.improvements_path.open("a") as f:
                                f.write(json.dumps(imp_rec) + "\n")
                except Exception as exc:
                    validation_status = f"invalid:{type(exc).__name__}"

        acc_cpu = round(self.cpu_by_cid[contract_id] + call_cpu, 5)
        self.cpu_by_cid[contract_id] = acc_cpu
        lb = int(s_res.get("lower_bound", min_lb))

        rec = {
            "puzzle_id": pid,
            "contract_id": contract_id,
            "ranking_methods": sorted(self.attributions[contract_id]),
            "ranking_scores": self.ranking_scores.get(contract_id, {}),
            "union_size": contract["union_size"],
            "input_count": contract["input_count"],
            "output_count": contract["output_count"],
            "shared_producers": contract["shared_producers"],
            "private_producers": contract["private_producers"],
            "boundary_type": contract["boundary_type"],
            "search_method": str(s_res.get("method_used", "hybrid")),
            "budget_tier": budget_tier,
            "budget_s": BUDGET_TIERS[budget_tier],
            "previous_budget_tier": prev["budget_tier"] if prev else None,
            "previous_budget_s": float(prev["budget_s"]) if prev else 0.0,
            "resumed_from_checkpoint": resumed,
            "cached_from_v2": False,
            "solver_status": norm_status,
            "proof_scope": proof_scope,
            "lower_bound": lb,
            "min_lb": min_lb,
            "lb_tightened": lb > min_lb,
            "states_explored": int(s_res.get("states_explored", 0)),
            "structural_delta": structural_delta,
            "physical_delta": physical_delta,
            "new_producers_selected": new_producers_selected,
            "cpu_seconds": round(call_cpu, 5),
            "cpu_seconds_accumulated": acc_cpu,
            "checkpoint_id": out_ckpt_id,
            "code_hash": SYNTH_CODE_HASH,
            "candidate_hash": candidate_hash,
            "validation_status": validation_status,
            "stage": stage,
        }
        self._record_eval(rec)
        return rec

    def _record_eval(self, rec: dict[str, Any]) -> None:
        cid = rec["contract_id"]
        tier = rec["budget_tier"]
        self.eval_cache[(cid, tier)] = rec
        prev = self.latest_by_cid.get(cid)
        if prev is None or TIER_INDEX.get(tier, -1) >= TIER_INDEX.get(prev["budget_tier"], -1):
            self.latest_by_cid[cid] = rec
        with self.eval_log_path.open("a") as f:
            f.write(json.dumps(rec, separators=(",", ":")) + "\n")

    def run_m2_integration(self, max_cpu_s: float = 40.0) -> dict[str, Any]:
        """Selectively run M2 MILP recombination on puzzles with complementary candidates."""
        t0 = cpu_now()
        results: list[dict[str, Any]] = []
        total_m2_saved = 0

        for pid in sorted(self.m2_pool):
            if (cpu_now() - t0) >= max_cpu_s or self.remaining_global_cpu() <= 5.0:
                break
            pool = self.m2_pool[pid]
            if not pool:
                continue
            puzzle = self.puzzles[pid]
            cur_prog = self.portfolio.programs[pid]
            try:
                m2_res = recombine_coupled_candidates(
                    puzzle,
                    cur_prog,
                    pool,
                    m2_seconds=min(2.0, max(0.2, max_cpu_s - (cpu_now() - t0)) * 0.7),
                    s4_seconds=0.25,
                )
                saved = 0
                if m2_res.get("program") is not None and len(m2_res["program"]) < len(cur_prog):
                    validate_candidate(puzzle, m2_res["program"])
                    saved = len(cur_prog) - len(m2_res["program"])
                    if self.portfolio.accept(pid, m2_res["program"], "v21_E4_M2"):
                        total_m2_saved += saved
                results.append(
                    {
                        "puzzle_id": pid,
                        "pool_size": len(pool),
                        "filtered_count": m2_res.get("filtered_count", 0),
                        "m2_status": m2_res.get("m2_status"),
                        "physical_before": len(cur_prog),
                        "physical_after": len(self.portfolio.programs[pid]),
                        "m2_saved": saved,
                        "cpu_seconds": round(float(m2_res.get("cpu_seconds", 0.0)), 4),
                    }
                )
            except Exception as exc:
                results.append(
                    {
                        "puzzle_id": pid,
                        "pool_size": len(pool),
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                )

        return {
            "puzzles_attempted": len(results),
            "total_m2_physical_saved": total_m2_saved,
            "cpu_seconds": round(cpu_now() - t0, 4),
            "details": results,
        }


def select_promotion_cohort(
    controller: SearchBudgetController,
    *,
    target_size: int = 36,
    exploration_frac: float = 0.15,
    seed: int = 20261129,
) -> list[dict[str, Any]]:
    """Select frozen cohort for E3 budget scaling.

    Excludes certified UNSAT contracts. Prioritizes:
      1. Partial structural improvement or novel useful producers
      2. Tightened lower bounds (lower_bound > min_lb) or G9 checkpoint availability
      3. High consensus ranking priority across R1–R4
      4. Fixed random exploration fraction (15%) — NEVER promoting solely by TIME_LIMIT.
    """
    rng = Random(seed + 777)
    eligible: list[dict[str, Any]] = []
    for cid, rec in controller.latest_by_cid.items():
        if rec["solver_status"] == "UNSAT" and rec["proof_scope"].startswith("regional_exact_"):
            continue
        if rec["solver_status"] == "SAT" and rec["structural_delta"] > 0:
            # Already improved at T0; still interesting if slack allows further reduction
            pass
        c_info = controller.bank[cid]
        scores = controller.ranking_scores.get(cid, {})
        ranks = controller.stratified_ranks.get(cid, {})
        best_rank = min(ranks.get(m, 999999) for m in ("R1", "R2", "R3", "R4"))
        progress_score = (
            100.0 * max(0, rec.get("structural_delta", 0))
            + 50.0 * max(0, rec.get("new_producers_selected", 0))
            + 25.0 * (1.0 if rec.get("lb_tightened") else 0.0)
            + 15.0 * (1.0 if rec.get("checkpoint_id") else 0.0)
            + 10.0 * (1.0 if c_info["features"].get("g9_eligible", 0.0) > 0.5 else 0.0)
            + 20.0 / (1.0 + best_rank / 200.0)
            + 5.0 * float(scores.get("R4", 0.0))
        )
        eligible.append(
            {
                "contract_id": cid,
                "puzzle_id": rec["puzzle_id"],
                "predicted_family": c_info["predicted_family"],
                "boundary_type": rec["boundary_type"],
                "t0_status": rec["solver_status"],
                "has_checkpoint": bool(rec.get("checkpoint_id")),
                "lb_tightened": bool(rec.get("lb_tightened")),
                "progress_score": round(progress_score, 5),
                "selection_reason": "priority",
            }
        )

    eligible.sort(key=lambda r: (-r["progress_score"], r["contract_id"]))
    n_explore = max(1, round(target_size * exploration_frac))
    n_priority = max(1, target_size - n_explore)

    # Cap per-puzzle count so E3 cohort spans many puzzles
    selected: list[dict[str, Any]] = []
    used_cids: set[str] = set()
    per_puzzle: Counter[str] = Counter()

    for item in eligible:
        if len(selected) >= n_priority:
            break
        if per_puzzle[item["puzzle_id"]] >= 2:
            continue
        selected.append(item)
        used_cids.add(item["contract_id"])
        per_puzzle[item["puzzle_id"]] += 1

    # Add random exploration slice from remaining non-UNSAT contracts
    rem_pool = [item for item in eligible if item["contract_id"] not in used_cids]
    rng.shuffle(rem_pool)
    for item in rem_pool:
        if len(selected) >= target_size:
            break
        if per_puzzle[item["puzzle_id"]] >= 3:
            continue
        item = dict(item)
        item["selection_reason"] = "random_exploration"
        selected.append(item)
        used_cids.add(item["contract_id"])
        per_puzzle[item["puzzle_id"]] += 1

    return selected

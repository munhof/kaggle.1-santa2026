"""Agent A2 — Contract Ranking for Competitive Solver v2.1.

Implements 5 deterministic contract ranking strategies over the frozen A1 bank:
  - R0: Random stratified (fixed seed, stratified by puzzle and predicted family)
  - R1: Structural coupling (shared producers, common consumers, cross-region edges,
        union size, input/output counts)
  - R2: Algebraic potential (sum/diff hits, exact divisibility, shared gcd, small
        output differences, powers/residues, 1-step input alignment)
  - R3: Private-cost opportunity (eliminable private producers, private */ chains,
        duplicated dependencies, hub reuse, unfrozen hubs / anchor opportunities)
  - R4: Learned ranking (L2-regularized logistic model trained on B0 benchmark
        contracts with strict GroupKFold CV by original B0 case_id, using strictly
        domain-invariant features to avoid recognizing synthetic origin).
"""
from __future__ import annotations

import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path
from random import Random
from time import process_time
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from elf_calculator.constructors.elf_baselines import Puzzle
from experiments.competitive_solver.boundary_optimizer import expand_flexible_boundaries
from experiments.competitive_solver.coupled_benchmark import build_b0_benchmark
from experiments.competitive_solver.coupled_miner import mine_coupled_contracts
from experiments.competitive_solver.coupled_synthesizer import synthesize_coupled
from experiments.competitive_solver.v21_contracts import (
    V21_RUN,
    _live_graph_and_maps,
    extract_contract_features,
    sha256_file,
)

RANKING_METHODS: tuple[str, ...] = ("R0", "R1", "R2", "R3", "R4")

# Strictly domain-invariant, puzzle-normalized features for R4 (no puzzle ID, no raw size)
R4_FEATURES: tuple[str, ...] = (
    "slack",
    "private_ratio",
    "shared_ratio",
    "input_output_ratio",
    "alg_pair_density",
    "out_in_1step_ratio",
    "mult_private_ratio",
    "is_flex_anchors",
    "is_flex_backward",
    "is_flex_forward",
    "is_flex_combined",
    "g9_eligible",
)


def score_r1_structural(feats: dict[str, float]) -> float:
    """R1 — Structural coupling score."""
    return round(
        2.5 * feats["shared_producers"]
        + 3.0 * feats["common_consumers"]
        + 2.0 * feats["cross_edges"]
        + 1.5 * feats["hub_nodes_in_union"]
        + 0.4 * feats["internal_fanout_sum"]
        + 0.35 * feats["union_size"]
        - 1.0 * feats["input_count"]
        - 0.3 * feats["output_count"]
        + 1.2 * feats["unfrozen_hubs_cnt"],
        6,
    )


def score_r2_algebraic(feats: dict[str, float]) -> float:
    """R2 — Algebraic potential score."""
    return round(
        3.5 * feats["alg_sum_diff_hits"]
        + 3.0 * feats["alg_exact_div_pairs"]
        + 2.0 * feats["alg_gcd_pairs"]
        + 2.5 * feats["alg_small_diff_pairs"]
        + 2.5 * feats["alg_power_mod_pairs"]
        + 4.0 * feats["alg_pair_density"]
        + 0.8 * feats["out_in_div_hits"]
        + 3.5 * feats["out_in_1step_ratio"]
        + 1.5 * feats["is_flex_anchors"]
        - 0.6 * feats["input_count"]
        + 0.5 * max(0.0, feats["slack"]),
        6,
    )


def score_r3_private_cost(feats: dict[str, float]) -> float:
    """R3 — Private-cost opportunity score."""
    return round(
        3.5 * feats["private_producers"]
        + 2.5 * feats["mult_private_cnt"]
        + 2.0 * feats["private_chain_edges"]
        + 1.5 * feats["duplicated_dep_score"]
        + 1.8 * feats["reused_input_cnt"]
        + 3.0 * feats["unfrozen_hubs_cnt"]
        + 2.0 * feats["is_flex_forward"]
        + 1.5 * feats["is_flex_combined"]
        + 1.5 * feats["g9_eligible"]
        - 0.9 * feats["input_count"]
        - 0.4 * feats["output_count"],
        6,
    )


def _sigmoid(z: np.ndarray) -> np.ndarray:
    z = np.clip(z, -30.0, 30.0)
    return 1.0 / (1.0 + np.exp(-z))


def _fit_logistic_l2(
    X: np.ndarray, y: np.ndarray, l2_reg: float = 2.0, max_iter: int = 50
) -> tuple[np.ndarray, float]:
    """Fit L2-regularized logistic regression with balanced class weights via IRLS."""
    n, d = X.shape
    pos = max(1.0, float(np.sum(y == 1)))
    neg = max(1.0, float(np.sum(y == 0)))
    w_sample = np.where(y == 1, n / (2.0 * pos), n / (2.0 * neg))

    # Augment X with bias column
    Xa = np.hstack([X, np.ones((n, 1), dtype=float)])
    reg = np.eye(d + 1, dtype=float) * (l2_reg / n)
    reg[d, d] = 1e-6  # minimal regularization on bias
    theta = np.zeros(d + 1, dtype=float)

    for _ in range(max_iter):
        p = _sigmoid(Xa @ theta)
        grad = (Xa.T @ (w_sample * (p - y))) / n + reg @ theta
        diag_w = w_sample * p * (1.0 - p) / n
        hess = (Xa.T * diag_w) @ Xa + reg
        try:
            step = np.linalg.solve(hess, grad)
        except np.linalg.LinAlgError:
            step = np.linalg.lstsq(hess, grad, rcond=None)[0]
        theta -= step
        if float(np.linalg.norm(step)) < 1e-7:
            break
    return theta[:d], float(theta[d])


def _roc_auc(y_true: np.ndarray, y_score: np.ndarray) -> float | None:
    pos = np.where(y_true == 1)[0]
    neg = np.where(y_true == 0)[0]
    if len(pos) == 0 or len(neg) == 0:
        return None
    wins = 0.0
    total = float(len(pos) * len(neg))
    for i in pos:
        s_i = y_score[i]
        wins += float(np.sum(s_i > y_score[neg])) + 0.5 * float(np.sum(s_i == y_score[neg]))
    return round(wins / total, 5)


def train_r4_model(
    seed: int = 20261129,
    budget_per_contract_s: float = 0.08,
) -> dict[str, Any]:
    """Train R4 learned ranking on B0 benchmark contracts with GroupKFold CV by case_id."""
    t0 = process_time()
    b0_cases = build_b0_benchmark()

    rows_X: list[list[float]] = []
    rows_y: list[int] = []
    groups: list[str] = []

    for c_idx, case in enumerate(b0_cases):
        puzzle = case["puzzle"] if isinstance(case["puzzle"], Puzzle) else Puzzle.from_dict(case["puzzle"])
        prog = case["incumbent_program"]
        case_id = str(puzzle.id)
        graph, consumers = _live_graph_and_maps(puzzle, prog)
        seeds = set(puzzle.starting_values)
        targets = set(puzzle.targets)

        base_contracts, _ = mine_coupled_contracts(
            puzzle,
            prog,
            max_contracts=12,
            min_region_size=2,
            max_region_size=5,
            max_union_size=10,
            max_inputs=10,
        )
        contracts_to_label: list[dict[str, Any]] = []
        for bc in base_contracts[:8]:
            contracts_to_label.append(bc)
            try:
                variants = expand_flexible_boundaries(
                    puzzle, prog, bc, max_variants=2, max_extra_anchors=4
                )
                contracts_to_label.extend(variants)
            except Exception:
                pass

        for j, c in enumerate(contracts_to_label):
            max_ops = int(c["original_union_cost"]) - 1
            if max_ops < 1:
                continue
            s_res = synthesize_coupled(
                c["inputs"],
                c["outputs"],
                puzzle.value_limit,
                max_ops=max_ops,
                budget_s=budget_per_contract_s,
                mode="hybrid",
                seed=seed + c_idx * 100 + j,
            )
            label = 1 if s_res["status"] == "SAT" else 0
            feats = extract_contract_features(c, graph, consumers, seeds, targets)
            rows_X.append([feats[f] for f in R4_FEATURES])
            rows_y.append(label)
            groups.append(case_id)

    X = np.array(rows_X, dtype=float)
    y = np.array(rows_y, dtype=int)
    n_samples = len(y)
    n_pos = int(np.sum(y == 1))

    # 5-fold GroupKFold split strictly by B0 case_id (no leakage across same puzzle)
    unique_groups = sorted(set(groups))
    rng = Random(seed)
    shuffled_groups = list(unique_groups)
    rng.shuffle(shuffled_groups)
    n_folds = min(5, len(shuffled_groups))
    group_to_fold = {g: i % n_folds for i, g in enumerate(shuffled_groups)}
    fold_ids = np.array([group_to_fold[g] for g in groups], dtype=int)

    oof_preds = np.zeros(n_samples, dtype=float)
    fold_aucs: list[float] = []
    for fold in range(n_folds):
        val_mask = fold_ids == fold
        tr_mask = ~val_mask
        if np.sum(y[tr_mask] == 1) == 0 or np.sum(y[tr_mask] == 0) == 0:
            oof_preds[val_mask] = 0.5
            continue
        mu = np.mean(X[tr_mask], axis=0)
        sd = np.std(X[tr_mask], axis=0)
        sd = np.where(sd < 1e-8, 1.0, sd)
        X_tr_s = (X[tr_mask] - mu) / sd
        X_va_s = (X[val_mask] - mu) / sd
        w, b = _fit_logistic_l2(X_tr_s, y[tr_mask], l2_reg=2.0)
        preds = _sigmoid(X_va_s @ w + b)
        oof_preds[val_mask] = preds
        f_auc = _roc_auc(y[val_mask], preds)
        if f_auc is not None:
            fold_aucs.append(f_auc)

    oof_auc = _roc_auc(y, oof_preds)

    # Fit final model on all B0 training contracts
    mu_all = np.mean(X, axis=0)
    sd_all = np.std(X, axis=0)
    sd_all = np.where(sd_all < 1e-8, 1.0, sd_all)
    X_all_s = (X - mu_all) / sd_all
    w_all, b_all = _fit_logistic_l2(X_all_s, y, l2_reg=2.0)

    valid_for_eval = bool(
        n_pos >= 10 and oof_auc is not None and oof_auc >= 0.60
    )

    return {
        "valid": valid_for_eval,
        "feature_names": list(R4_FEATURES),
        "n_samples": n_samples,
        "n_positive": n_pos,
        "n_negative": n_samples - n_pos,
        "n_groups": len(unique_groups),
        "n_folds": n_folds,
        "oof_roc_auc": oof_auc,
        "fold_roc_aucs": fold_aucs,
        "mean": [round(float(v), 6) for v in mu_all],
        "std": [round(float(v), 6) for v in sd_all],
        "weights": {
            f: round(float(w_all[i]), 6) for i, f in enumerate(R4_FEATURES)
        },
        "bias": round(float(b_all), 6),
        "train_cpu_seconds": round(process_time() - t0, 4),
    }


def score_r4_learned(feats: dict[str, float], model: dict[str, Any]) -> float:
    z = float(model["bias"])
    mu = model["mean"]
    sd = model["std"]
    weights = model["weights"]
    for i, f in enumerate(model["feature_names"]):
        val = (float(feats[f]) - mu[i]) / sd[i]
        z += weights[f] * val
    z = max(-30.0, min(30.0, z))
    return round(1.0 / (1.0 + math.exp(-z)), 6)


def _stratified_order_by_score(
    contracts: list[dict[str, Any]],
    scores: dict[str, float],
    *,
    seed: int = 20261129,
) -> list[str]:
    """Build a puzzle- and family-stratified ordering using per-puzzle score ranking.

    Within each puzzle, contracts are ordered by descending score (deterministic tie-break
    on contract_id). Across puzzles, we interleave round-robin across predicted families
    so coverage never collapses onto a handful of large puzzles.
    """
    by_puzzle: dict[str, list[dict[str, Any]]] = defaultdict(list)
    puzzle_family: dict[str, str] = {}
    for c in contracts:
        pid = c["puzzle_id"]
        by_puzzle[pid].append(c)
        puzzle_family[pid] = c.get("predicted_family", "unknown")

    for pid, clist in by_puzzle.items():
        clist.sort(key=lambda c: (-scores[c["contract_id"]], c["contract_id"]))

    # Group puzzles by predicted family and interleave families deterministically
    by_family: dict[str, list[str]] = defaultdict(list)
    for pid in sorted(by_puzzle):
        by_family[puzzle_family[pid]].append(pid)

    rng = Random(seed)
    for fam in sorted(by_family):
        rng.shuffle(by_family[fam])

    # Build interleaved puzzle cycle across families
    fams = sorted(by_family)
    puzzle_cycle: list[str] = []
    f_idx = {fam: 0 for fam in fams}
    while len(puzzle_cycle) < len(by_puzzle):
        for fam in fams:
            if f_idx[fam] < len(by_family[fam]):
                puzzle_cycle.append(by_family[fam][f_idx[fam]])
                f_idx[fam] += 1

    # Round-robin across puzzle_cycle
    p_ptr = {pid: 0 for pid in puzzle_cycle}
    ordered_cids: list[str] = []
    total = len(contracts)
    while len(ordered_cids) < total:
        added_any = False
        for pid in puzzle_cycle:
            idx = p_ptr[pid]
            if idx < len(by_puzzle[pid]):
                ordered_cids.append(by_puzzle[pid][idx]["contract_id"])
                p_ptr[pid] = idx + 1
                added_any = True
        if not added_any:
            break
    return ordered_cids


def _spearman_corr(ranks_a: dict[str, int], ranks_b: dict[str, int], keys: list[str]) -> float:
    a = np.array([ranks_a[k] for k in keys], dtype=float)
    b = np.array([ranks_b[k] for k in keys], dtype=float)
    if len(a) < 2:
        return 0.0
    a -= np.mean(a)
    b -= np.mean(b)
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom == 0.0:
        return 0.0
    return round(float(np.dot(a, b) / denom), 5)


def run_ranking_pipeline(
    out_dir: Path = V21_RUN,
    *,
    seed: int = 20261129,
) -> dict[str, Any]:
    """Score the frozen A1 contract bank with R0–R4, compare, and test stability."""
    t0 = process_time()
    bank_path = out_dir / "contracts/contract_bank.jsonl"
    if not bank_path.exists():
        raise FileNotFoundError(f"Frozen contract bank not found at {bank_path}")

    contracts = [json.loads(line) for line in bank_path.open() if line.strip()]
    ranking_dir = out_dir / "ranking"
    ranking_dir.mkdir(parents=True, exist_ok=True)

    # Train R4 on B0 benchmark cases with GroupKFold CV
    r4_model = train_r4_model(seed=seed)
    (ranking_dir / "r4_model.json").write_text(json.dumps(r4_model, indent=2) + "\n")

    # Compute deterministic scores for R0–R4
    rng_r0 = Random(seed)
    scores_by_method: dict[str, dict[str, float]] = {m: {} for m in RANKING_METHODS}

    for c in contracts:
        cid = c["contract_id"]
        feats = c["features"]
        scores_by_method["R0"][cid] = round(rng_r0.random(), 6)
        scores_by_method["R1"][cid] = score_r1_structural(feats)
        scores_by_method["R2"][cid] = score_r2_algebraic(feats)
        scores_by_method["R3"][cid] = score_r3_private_cost(feats)
        scores_by_method["R4"][cid] = score_r4_learned(feats, r4_model)

    # Build both stratified and global rank tables
    stratified_orders: dict[str, list[str]] = {}
    stratified_ranks: dict[str, dict[str, int]] = {}
    global_ranks: dict[str, dict[str, int]] = {}

    for m_idx, m in enumerate(RANKING_METHODS):
        s_map = scores_by_method[m]
        order = _stratified_order_by_score(contracts, s_map, seed=seed + m_idx * 17)
        stratified_orders[m] = order
        stratified_ranks[m] = {cid: pos + 1 for pos, cid in enumerate(order)}
        g_order = sorted(s_map.keys(), key=lambda cid: (-s_map[cid], cid))
        global_ranks[m] = {cid: pos + 1 for pos, cid in enumerate(g_order)}

    # Write ranking/scores.jsonl
    scores_path = ranking_dir / "scores.jsonl"
    with scores_path.open("w") as f:
        for c in contracts:
            cid = c["contract_id"]
            rec = {
                "contract_id": cid,
                "puzzle_id": c["puzzle_id"],
                "predicted_family": c["predicted_family"],
                "boundary_type": c["boundary_type"],
                "v2_certified_unsat": c.get("v2_status") == "UNSAT",
                "scores": {m: scores_by_method[m][cid] for m in RANKING_METHODS},
                "stratified_ranks": {m: stratified_ranks[m][cid] for m in RANKING_METHODS},
                "global_ranks": {m: global_ranks[m][cid] for m in RANKING_METHODS},
            }
            f.write(json.dumps(rec, separators=(",", ":")) + "\n")

    # Pairwise comparisons: Spearman correlation and Top-250 / Top-1000 Jaccard overlap
    all_cids = [c["contract_id"] for c in contracts]
    spearman_global: dict[str, dict[str, float]] = {}
    top250_jaccard: dict[str, dict[str, float]] = {}
    top1000_jaccard: dict[str, dict[str, float]] = {}
    for m1 in RANKING_METHODS:
        spearman_global[m1] = {}
        top250_jaccard[m1] = {}
        top1000_jaccard[m1] = {}
        s1_250 = set(stratified_orders[m1][:250])
        s1_1000 = set(stratified_orders[m1][:1000])
        for m2 in RANKING_METHODS:
            spearman_global[m1][m2] = _spearman_corr(
                global_ranks[m1], global_ranks[m2], all_cids
            )
            s2_250 = set(stratified_orders[m2][:250])
            s2_1000 = set(stratified_orders[m2][:1000])
            top250_jaccard[m1][m2] = round(
                len(s1_250 & s2_250) / max(1, len(s1_250 | s2_250)), 4
            )
            top1000_jaccard[m1][m2] = round(
                len(s1_1000 & s2_1000) / max(1, len(s1_1000 | s2_1000)), 4
            )

    comparisons = {
        "total_contracts_ranked": len(contracts),
        "methods": list(RANKING_METHODS),
        "r4_valid_for_eval": r4_model["valid"],
        "r4_oof_roc_auc": r4_model["oof_roc_auc"],
        "spearman_global_rank": spearman_global,
        "top250_stratified_jaccard": top250_jaccard,
        "top1000_stratified_jaccard": top1000_jaccard,
        "cpu_seconds": round(process_time() - t0, 4),
    }
    (ranking_dir / "comparisons.json").write_text(json.dumps(comparisons, indent=2) + "\n")

    # Stability report: check domain shift between B0 and scored features + R0 seed stability
    scored_X = np.array(
        [[c["features"][f] for f in R4_FEATURES] for c in contracts], dtype=float
    )
    feature_shift: dict[str, dict[str, float]] = {}
    for i, f in enumerate(R4_FEATURES):
        b0_mu = r4_model["mean"][i]
        b0_sd = r4_model["std"][i]
        sc_mu = float(np.mean(scored_X[:, i]))
        sc_sd = float(np.std(scored_X[:, i]))
        feature_shift[f] = {
            "b0_mean": round(b0_mu, 5),
            "b0_std": round(b0_sd, 5),
            "scored_mean": round(sc_mu, 5),
            "scored_std": round(sc_sd, 5),
            "mean_shift_in_b0_sds": round((sc_mu - b0_mu) / max(1e-6, b0_sd), 4),
        }

    # Check determinism / bootstrap stability of top-250 family balance
    by_cid = {c["contract_id"]: c for c in contracts}
    top250_balance: dict[str, dict[str, Any]] = {}
    for m in RANKING_METHODS:
        top = [by_cid[cid] for cid in stratified_orders[m][:250]]
        top250_balance[m] = {
            "unique_puzzles": len({c["puzzle_id"] for c in top}),
            "by_family": dict(Counter(c["predicted_family"] for c in top)),
            "by_boundary_type": dict(Counter(c["boundary_type"] for c in top)),
        }

    stability = {
        "seed": seed,
        "r4_cv_summary": {
            "valid": r4_model["valid"],
            "n_samples": r4_model["n_samples"],
            "n_positive": r4_model["n_positive"],
            "n_groups": r4_model["n_groups"],
            "oof_roc_auc": r4_model["oof_roc_auc"],
            "fold_roc_aucs": r4_model["fold_roc_aucs"],
            "weights": r4_model["weights"],
        },
        "r4_feature_domain_shift": feature_shift,
        "top250_stratified_balance": top250_balance,
        "scores_sha256": sha256_file(scores_path),
    }
    (ranking_dir / "stability_report.json").write_text(json.dumps(stability, indent=2) + "\n")
    return comparisons


if __name__ == "__main__":
    comp = run_ranking_pipeline()
    print(
        f"[A2 Ranking] ranked={comp['total_contracts_ranked']} | "
        f"R4 valid={comp['r4_valid_for_eval']} (OOF AUC={comp['r4_oof_roc_auc']}) | "
        f"cpu={comp['cpu_seconds']}s",
        flush=True,
    )

"""Deterministic arithmetic feature extraction for Santa 2026 family classification.

Allowed predictor columns ONLY:
    - starting_values
    - targets
    - value_limit
    - registers

Strictly forbidden as predictors:
    - family, design_tier, lower_bound, and any feature from incumbent programs.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
from fractions import Fraction
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

import numpy as np

FAMILIES: Tuple[str, ...] = (
    "independent",
    "shared",
    "mixed",
    "multiplicative",
    "tiny",
)
FAMILY_TO_IDX: Dict[str, int] = {f: i for i, f in enumerate(FAMILIES)}

ALLOWED_PREDICTOR_COLUMNS: Tuple[str, ...] = (
    "starting_values",
    "targets",
    "value_limit",
    "registers",
)
FORBIDDEN_COLUMNS: Tuple[str, ...] = (
    "family",
    "design_tier",
    "lower_bound",
    "program",
    "instructions",
    "cost",
)

SMALL_PRIMES_VAL: Tuple[int, ...] = (2, 3, 5, 7, 11, 13)
SMOOTH_PRIMES_31: Tuple[int, ...] = (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31)


def _parse_int_list(val: Any) -> List[int]:
    if isinstance(val, str):
        parsed = json.loads(val)
    else:
        parsed = list(val)
    return [int(x) for x in parsed]


def _p_adic_val(n: int, p: int) -> int:
    if n <= 0:
        return 0
    v = 0
    while n % p == 0:
        n //= p
        v += 1
    return v


def _smooth31_residual(n: int) -> int:
    if n <= 1:
        return 1
    r = n
    for p in SMOOTH_PRIMES_31:
        while r % p == 0:
            r //= p
    return r


def _rel_dist_to_power(x: int, base: int) -> float:
    if x <= 0 or base <= 1:
        return 1.0
    k = int(math.log(x, base))
    candidates = []
    for e in (max(0, k - 1), k, k + 1):
        try:
            p = base**e
            candidates.append(abs(x - p) / x)
        except OverflowError:
            pass
    return min(candidates) if candidates else 1.0


def _stats(vals: Sequence[float]) -> Tuple[float, float, float, float, float, float, float]:
    """Return (min, max, mean, std, median, q25, q75) for a sequence of floats."""
    if not vals:
        return (0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    arr = np.asarray(vals, dtype=np.float64)
    q25, med, q75 = np.percentile(arr, [25.0, 50.0, 75.0])
    return (
        float(np.min(arr)),
        float(np.max(arr)),
        float(np.mean(arr)),
        float(np.std(arr)),
        float(med),
        float(q25),
        float(q75),
    )


def extract_puzzle_features(row: Dict[str, Any]) -> Dict[str, float]:
    """Extract arithmetic features strictly from allowed columns of a single puzzle row.

    Raises ValueError if required allowed columns are missing.
    Explicitly ignores any forbidden columns if present in the input dict.
    """
    for col in ALLOWED_PREDICTOR_COLUMNS:
        if col not in row:
            raise ValueError(f"Missing required predictor column: {col}")

    # Strictly project onto allowed predictor columns only
    seeds = sorted(_parse_int_list(row["starting_values"]))
    targets = sorted(_parse_int_list(row["targets"]))
    value_limit = int(row["value_limit"])
    registers = int(row["registers"])

    n_seeds = len(seeds)
    n_targets = len(targets)
    log2_vlim = math.log2(max(value_limit, 1))

    # 1. Basic counts and limits
    feats: Dict[str, float] = {
        "n_seeds": float(n_seeds),
        "n_targets": float(n_targets),
        "registers": float(registers),
        "log2_value_limit": log2_vlim,
        "target_to_seed_count_ratio": float(n_targets) / float(max(n_seeds, 1)),
    }

    # 2. Log2 magnitudes of seeds and targets
    seed_log2 = [math.log2(max(s, 1)) for s in seeds]
    s_min, s_max, s_mean, s_std, s_med, s_q25, s_q75 = _stats(seed_log2)
    feats["seed_log2_min"] = s_min
    feats["seed_log2_max"] = s_max
    feats["seed_log2_mean"] = s_mean
    feats["seed_log2_std"] = s_std
    feats["seed_log2_range"] = s_max - s_min
    feats["seed_log2_iqr"] = s_q75 - s_q25

    target_log2 = [math.log2(max(t, 1)) for t in targets]
    t_min, t_max, t_mean, t_std, t_med, t_q25, t_q75 = _stats(target_log2)
    feats["target_log2_min"] = t_min
    feats["target_log2_max"] = t_max
    feats["target_log2_mean"] = t_mean
    feats["target_log2_std"] = t_std
    feats["target_log2_range"] = t_max - t_min
    feats["target_log2_iqr"] = t_q75 - t_q25
    feats["target_log2_median"] = t_med
    feats["target_log2_q25"] = t_q25
    feats["target_log2_q75"] = t_q75

    # Shape / top-heaviness of target log2 distribution
    if t_std > 1e-12 and n_targets >= 3:
        t_arr = np.asarray(target_log2, dtype=np.float64)
        feats["target_log2_skew"] = float(np.mean(((t_arr - t_mean) / t_std) ** 3))
    else:
        feats["target_log2_skew"] = 0.0

    feats["target_frac_top_1bit"] = float(
        sum(1 for lv in target_log2 if (t_max - lv) <= 1.0)
    ) / float(max(n_targets, 1))
    feats["target_frac_top_3bits"] = float(
        sum(1 for lv in target_log2 if (t_max - lv) <= 3.0)
    ) / float(max(n_targets, 1))
    top_half_range = t_max - t_med
    bot_half_range = t_med - t_min
    feats["target_log2_top_half_range"] = top_half_range
    feats["target_log2_bot_half_range"] = bot_half_range
    feats["target_log2_half_range_ratio"] = top_half_range / (bot_half_range + 1e-6)
    feats["target_log2_max_over_min"] = t_max / (t_min + 1.0)

    # 3. Dispersion / spread of targets (normalized gaps, log-gap stats)
    max_t = max(targets) if targets else 1
    adj_diffs = [targets[i + 1] - targets[i] for i in range(n_targets - 1)]
    log_gaps = [target_log2[i + 1] - target_log2[i] for i in range(n_targets - 1)]
    norm_gaps = [float(d) / float(max(max_t, 1)) for d in adj_diffs]
    rel_gaps = [
        float(targets[i + 1] - targets[i]) / float(max(targets[i], 1))
        for i in range(n_targets - 1)
    ]

    lg_min, lg_max, lg_mean, lg_std, lg_med, lg_q25, lg_q75 = _stats(log_gaps)
    feats["log_gap_min"] = lg_min
    feats["log_gap_max"] = lg_max
    feats["log_gap_mean"] = lg_mean
    feats["log_gap_std"] = lg_std
    feats["log_gap_median"] = lg_med
    feats["log_gap_iqr"] = lg_q75 - lg_q25
    n_adj = max(len(log_gaps), 1)
    feats["log_gap_lt_001_frac"] = float(sum(1 for g in log_gaps if g < 0.01)) / n_adj
    feats["log_gap_lt_01_frac"] = float(sum(1 for g in log_gaps if g < 0.1)) / n_adj
    feats["log_gap_lt_1_frac"] = float(sum(1 for g in log_gaps if g < 1.0)) / n_adj

    ng_min, ng_max, ng_mean, _, ng_med, _, _ = _stats(norm_gaps)
    feats["norm_gap_min"] = ng_min
    feats["norm_gap_max"] = ng_max
    feats["norm_gap_mean"] = ng_mean
    feats["norm_gap_median"] = ng_med

    rg_min, _, rg_mean, _, rg_med, _, _ = _stats(rel_gaps)
    feats["rel_gap_min"] = rg_min
    feats["rel_gap_mean"] = rg_mean
    feats["rel_gap_median"] = rg_med
    feats["rel_gap_lt_1e4_frac"] = float(sum(1 for g in rel_gaps if g < 1e-4)) / n_adj
    feats["rel_gap_lt_1e2_frac"] = float(sum(1 for g in rel_gaps if g < 1e-2)) / n_adj

    # 4. GCD among targets & 6. Multiplicative relations & 7. Approximate rational ratios & 8. Pairwise diffs
    overall_t_gcd = targets[0] if targets else 1
    for t in targets[1:]:
        overall_t_gcd = math.gcd(overall_t_gcd, t)
    feats["target_overall_gcd_log2"] = math.log2(max(overall_t_gcd, 1))

    n_pairs = n_targets * (n_targets - 1) // 2
    pair_gcd_gt1 = 0
    pair_gcd_gt10 = 0
    pair_gcd_log2s: List[float] = []
    pair_gcd_rel_max = 0.0

    exact_div_cnt = 0
    near_int_1e3_cnt = 0
    near_int_1e5_cnt = 0
    near_small_int_cnt = 0
    small_rat_approx_cnt = 0
    small_rat_exact_cnt = 0
    has_exact_mult = [False] * n_targets

    pair_diff_log2s: List[float] = []
    pair_diff_lt_1e4 = 0
    pair_diff_lt_1e6 = 0
    pair_diff_smooth31 = 0
    pair_diff_div_seed = 0

    gt1_seeds = [s for s in seeds if s > 1]

    for i in range(n_targets):
        a = targets[i]
        la = max(target_log2[i], 1.0)
        for j in range(i + 1, n_targets):
            b = targets[j]
            g = math.gcd(a, b)
            if g > 1:
                pair_gcd_gt1 += 1
            if g > 10:
                pair_gcd_gt10 += 1
            lg = math.log2(max(g, 1))
            pair_gcd_log2s.append(lg)
            rel_g = lg / la
            if rel_g > pair_gcd_rel_max:
                pair_gcd_rel_max = rel_g

            # Multiplicative relations (a <= b since targets sorted)
            if a > 0:
                if b % a == 0:
                    exact_div_cnt += 1
                    has_exact_mult[i] = True
                    has_exact_mult[j] = True
                ratio = b / a
                r_int = round(ratio)
                if r_int >= 2:
                    rel_err = abs(ratio - r_int) / r_int
                    if rel_err < 1e-3:
                        near_int_1e3_cnt += 1
                        if r_int <= 64:
                            near_small_int_cnt += 1
                    if rel_err < 1e-5:
                        near_int_1e5_cnt += 1

                # Approximate rational ratios with denominator <= 12, numerator <= 32
                if ratio <= 32.5:
                    frac = Fraction(b, a).limit_denominator(12)
                    p_num, q_den = frac.numerator, frac.denominator
                    if 1 <= q_den <= 12 and 1 <= p_num <= 32:
                        if b * q_den == a * p_num:
                            small_rat_exact_cnt += 1
                            small_rat_approx_cnt += 1
                        elif abs(ratio - (p_num / q_den)) / ratio < 1e-4:
                            small_rat_approx_cnt += 1

            # Pairwise differences
            d = b - a
            if d > 0:
                pair_diff_log2s.append(math.log2(d))
                if d < 10_000:
                    pair_diff_lt_1e4 += 1
                if d < 1_000_000:
                    pair_diff_lt_1e6 += 1
                if _smooth31_residual(d) == 1:
                    pair_diff_smooth31 += 1
                if gt1_seeds and any(d % s == 0 for s in gt1_seeds):
                    pair_diff_div_seed += 1

    denom_pairs = float(max(n_pairs, 1))
    feats["target_pair_gcd_gt1_frac"] = float(pair_gcd_gt1) / denom_pairs
    feats["target_pair_gcd_gt10_frac"] = float(pair_gcd_gt10) / denom_pairs
    feats["target_pair_gcd_max_log2"] = max(pair_gcd_log2s) if pair_gcd_log2s else 0.0
    feats["target_pair_gcd_mean_log2"] = (
        float(np.mean(pair_gcd_log2s)) if pair_gcd_log2s else 0.0
    )
    feats["target_pair_gcd_max_rel_log2"] = pair_gcd_rel_max

    feats["target_exact_div_frac"] = float(exact_div_cnt) / denom_pairs
    feats["target_near_int_ratio_1e3_frac"] = float(near_int_1e3_cnt) / denom_pairs
    feats["target_near_int_ratio_1e5_frac"] = float(near_int_1e5_cnt) / denom_pairs
    feats["target_near_small_int_mult_frac"] = float(near_small_int_cnt) / denom_pairs
    feats["target_has_exact_mult_frac"] = float(sum(has_exact_mult)) / float(
        max(n_targets, 1)
    )
    feats["target_small_rat_ratio_frac"] = float(small_rat_approx_cnt) / denom_pairs
    feats["target_exact_small_rat_frac"] = float(small_rat_exact_cnt) / denom_pairs

    pd_min, _, pd_mean, _, pd_med, _, _ = _stats(pair_diff_log2s)
    feats["pair_diff_log2_min"] = pd_min
    feats["pair_diff_log2_median"] = pd_med
    feats["pair_diff_log2_mean"] = pd_mean
    feats["pair_diff_lt_1e4_frac"] = float(pair_diff_lt_1e4) / denom_pairs
    feats["pair_diff_lt_1e6_frac"] = float(pair_diff_lt_1e6) / denom_pairs
    feats["pair_diff_smooth31_frac"] = float(pair_diff_smooth31) / denom_pairs
    feats["pair_diff_div_by_seed_frac"] = float(pair_diff_div_seed) / denom_pairs

    # 5. GCD among seeds
    overall_s_gcd = seeds[0] if seeds else 1
    for s in seeds[1:]:
        overall_s_gcd = math.gcd(overall_s_gcd, s)
    feats["seed_overall_gcd_log2"] = math.log2(max(overall_s_gcd, 1))
    n_spairs = n_seeds * (n_seeds - 1) // 2
    spair_gt1 = 0
    spair_max_log2 = 0.0
    for i in range(n_seeds):
        for j in range(i + 1, n_seeds):
            g = math.gcd(seeds[i], seeds[j])
            if g > 1:
                spair_gt1 += 1
            lg = math.log2(max(g, 1))
            if lg > spair_max_log2:
                spair_max_log2 = lg
    feats["seed_pair_gcd_gt1_frac"] = float(spair_gt1) / float(max(n_spairs, 1))
    feats["seed_pair_gcd_max_log2"] = spair_max_log2

    # 8. Adjacent target differences
    pos_adj_diffs = [d for d in adj_diffs if d > 0]
    adj_diff_log2s = [math.log2(d) for d in pos_adj_diffs]
    ad_min, _, ad_mean, ad_std, ad_med, _, _ = _stats(adj_diff_log2s)
    feats["adj_diff_log2_min"] = ad_min
    feats["adj_diff_log2_median"] = ad_med
    feats["adj_diff_log2_mean"] = ad_mean
    feats["adj_diff_log2_std"] = ad_std
    denom_ad = float(max(len(pos_adj_diffs), 1))
    feats["adj_diff_lt_1e4_frac"] = (
        float(sum(1 for d in pos_adj_diffs if d < 10_000)) / denom_ad
    )
    feats["adj_diff_lt_1e6_frac"] = (
        float(sum(1 for d in pos_adj_diffs if d < 1_000_000)) / denom_ad
    )
    feats["adj_diff_smooth31_frac"] = (
        float(sum(1 for d in pos_adj_diffs if _smooth31_residual(d) == 1)) / denom_ad
    )
    feats["adj_diff_div_by_seed_frac"] = (
        float(
            sum(
                1
                for d in pos_adj_diffs
                if gt1_seeds and any(d % s == 0 for s in gt1_seeds)
            )
        )
        / denom_ad
    )

    # 9. Density of small prime factors in targets and adjacent target differences
    denom_t = float(max(n_targets, 1))
    for p in SMALL_PRIMES_VAL:
        feats[f"target_vp_mean_{p}"] = (
            float(sum(_p_adic_val(t, p) for t in targets)) / denom_t
        )
    for p in (2, 3, 5):
        feats[f"target_div_{p}_frac"] = (
            float(sum(1 for t in targets if t % p == 0)) / denom_t
        )

    smooth_res_ratios = []
    smooth_exact_cnt = 0
    for t, lt in zip(targets, target_log2):
        res = _smooth31_residual(t)
        if res == 1:
            smooth_exact_cnt += 1
        smooth_res_ratios.append(math.log2(max(res, 1)) / max(lt, 1.0))
    feats["target_smooth31_res_ratio_mean"] = (
        float(np.mean(smooth_res_ratios)) if smooth_res_ratios else 0.0
    )
    feats["target_smooth31_frac"] = float(smooth_exact_cnt) / denom_t

    for p in (2, 3, 5):
        feats[f"adj_diff_vp_mean_{p}"] = (
            float(sum(_p_adic_val(d, p) for d in pos_adj_diffs)) / denom_ad
        )
        feats[f"adj_diff_div_{p}_frac"] = (
            float(sum(1 for d in pos_adj_diffs if d % p == 0)) / denom_ad
        )
    ad_smooth_ratios = [
        math.log2(max(_smooth31_residual(d), 1)) / max(math.log2(d), 1.0)
        for d in pos_adj_diffs
    ]
    feats["adj_diff_smooth31_res_ratio_mean"] = (
        float(np.mean(ad_smooth_ratios)) if ad_smooth_ratios else 0.0
    )

    # 10. Distances to powers (2, 3, or seeds >= 2)
    dist_p2 = [_rel_dist_to_power(t, 2) for t in targets]
    dist_p3 = [_rel_dist_to_power(t, 3) for t in targets]
    dist_ps = [
        min((_rel_dist_to_power(t, s) for s in gt1_seeds), default=1.0)
        for t in targets
    ]
    feats["target_dist_pow2_min"] = min(dist_p2) if dist_p2 else 1.0
    feats["target_dist_pow2_mean"] = float(np.mean(dist_p2)) if dist_p2 else 1.0
    feats["target_dist_pow3_min"] = min(dist_p3) if dist_p3 else 1.0
    feats["target_dist_pow3_mean"] = float(np.mean(dist_p3)) if dist_p3 else 1.0
    feats["target_dist_pow_seed_min"] = min(dist_ps) if dist_ps else 1.0
    feats["target_dist_pow_seed_mean"] = float(np.mean(dist_ps)) if dist_ps else 1.0

    # 11. Seed-to-target relations
    feats["target_div_by_any_seed_frac"] = (
        float(
            sum(1 for t in targets if gt1_seeds and any(t % s == 0 for s in gt1_seeds))
        )
        / denom_t
    )
    feats["target_div_by_all_seeds_frac"] = (
        float(
            sum(1 for t in targets if gt1_seeds and all(t % s == 0 for s in gt1_seeds))
        )
        / denom_t
    )
    max_seed = max(seeds) if seeds else 1
    feats["target_lt_100x_max_seed_frac"] = (
        float(sum(1 for t in targets if t < max_seed * 100)) / denom_t
    )
    mean_t = float(np.mean([float(t) for t in targets])) if targets else 1.0
    mean_s = float(np.mean([float(s) for s in seeds])) if seeds else 1.0
    feats["log2_mean_target_to_mean_seed"] = math.log2(
        max(mean_t / max(mean_s, 1e-9), 1e-9)
    )
    feats["max_target_to_vlim_ratio"] = float(max_t) / float(max(value_limit, 1))
    feats["log2_vlim_minus_log2_max_target"] = log2_vlim - t_max

    return feats


def compute_feature_hash(feature_names: Sequence[str], X: np.ndarray) -> str:
    """Compute deterministic SHA-256 over sorted feature names and float64 matrix."""
    names_sorted = sorted(feature_names)
    if list(feature_names) != names_sorted:
        idx = [feature_names.index(n) for n in names_sorted]
        X_canon = np.ascontiguousarray(X[:, idx], dtype="<f8")
    else:
        X_canon = np.ascontiguousarray(X, dtype="<f8")
    # Canonicalize -0.0 -> 0.0
    X_canon = np.where(X_canon == 0.0, 0.0, X_canon).astype("<f8", copy=False)

    h = hashlib.sha256()
    h.update(json.dumps(names_sorted, separators=(",", ":")).encode("utf-8"))
    h.update(b"\n")
    h.update(f"{X_canon.shape[0]}x{X_canon.shape[1]}".encode("utf-8"))
    h.update(b"\n")
    h.update(X_canon.tobytes())
    return h.hexdigest()


def extract_feature_matrix(
    rows: Sequence[Dict[str, Any]],
) -> Tuple[np.ndarray, List[str], str]:
    """Extract sorted-column float64 feature matrix, feature names, and SHA-256 hash."""
    if not rows:
        raise ValueError("Cannot extract features from empty dataset")
    feat_dicts = [extract_puzzle_features(r) for r in rows]
    feature_names = sorted(feat_dicts[0].keys())
    X = np.zeros((len(rows), len(feature_names)), dtype=np.float64)
    for i, fd in enumerate(feat_dicts):
        for j, name in enumerate(feature_names):
            val = float(fd[name])
            if not math.isfinite(val):
                val = 0.0
            X[i, j] = val
    fhash = compute_feature_hash(feature_names, X)
    return X, feature_names, fhash


def load_puzzles_csv(
    csv_path: Path | str,
    require_labels: bool = False,
) -> Tuple[List[str], List[Dict[str, Any]], np.ndarray | None]:
    """Load puzzle rows strictly projecting predictors to ALLOWED_PREDICTOR_COLUMNS.

    Labels (`family`) are returned separately as integer array y only when require_labels=True.
    """
    ids: List[str] = []
    predictor_rows: List[Dict[str, Any]] = []
    labels: List[int] = []
    with open(csv_path, "r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            ids.append(row["id"])
            # Strictly keep ONLY allowed predictor columns
            clean_row = {col: row[col] for col in ALLOWED_PREDICTOR_COLUMNS}
            predictor_rows.append(clean_row)
            if require_labels:
                fam = row["family"].strip()
                if fam not in FAMILY_TO_IDX:
                    raise ValueError(f"Unknown family label: {fam}")
                labels.append(FAMILY_TO_IDX[fam])
    y = np.asarray(labels, dtype=np.int64) if require_labels else None
    return ids, predictor_rows, y

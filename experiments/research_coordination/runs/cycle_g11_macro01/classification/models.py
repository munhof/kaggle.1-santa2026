"""Pure Python + NumPy supervised family classification models for Santa 2026.

Implements 5 models with a uniform fit / predict_proba / predict / to_dict interface:
    1. DummyClassifier (empirical class prior baseline)
    2. HeuristicRules (interpretable arithmetic rule baseline)
    3. LogisticRegression (L2-regularized multinomial softmax via L-BFGS)
    4. RandomForest (pure NumPy ensemble of Gini decision trees)
    5. HistGradientBoosting (pure NumPy multiclass GBDT with histogram splits & L2 leaf reg)
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from features import FAMILIES, FAMILY_TO_IDX

N_CLASSES = len(FAMILIES)


def _softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - np.max(logits, axis=1, keepdims=True)
    exps = np.exp(shifted)
    probs = exps / np.sum(exps, axis=1, keepdims=True)
    return _normalize_proba(probs)


def _normalize_proba(probs: np.ndarray) -> np.ndarray:
    p = np.asarray(probs, dtype=np.float64)
    p = np.clip(p, 0.0, 1.0)
    row_sums = np.sum(p, axis=1, keepdims=True)
    zero_mask = row_sums[:, 0] <= 0.0
    if np.any(zero_mask):
        p[zero_mask] = 1.0 / p.shape[1]
        row_sums = np.sum(p, axis=1, keepdims=True)
    p = p / row_sums
    return p


class BaseClassifier:
    name: str = "BaseClassifier"

    def fit(
        self, X: np.ndarray, y: np.ndarray, feature_names: Optional[Sequence[str]] = None
    ) -> "BaseClassifier":
        raise NotImplementedError

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        raise NotImplementedError

    def predict(self, X: np.ndarray) -> np.ndarray:
        return np.argmax(self.predict_proba(X), axis=1).astype(np.int64)

    def to_dict(self) -> Dict[str, Any]:
        raise NotImplementedError

    def model_hash(self) -> str:
        payload = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# 1. DummyClassifier
# ---------------------------------------------------------------------------
class DummyClassifier(BaseClassifier):
    """Empirical prior probability baseline (predicts most frequent class)."""

    name = "DummyClassifier"

    def __init__(self, alpha: float = 1e-6) -> None:
        self.alpha = float(alpha)
        self.priors_: np.ndarray = np.full(N_CLASSES, 1.0 / N_CLASSES, dtype=np.float64)

    def fit(
        self, X: np.ndarray, y: np.ndarray, feature_names: Optional[Sequence[str]] = None
    ) -> "DummyClassifier":
        counts = np.bincount(y, minlength=N_CLASSES).astype(np.float64)
        self.priors_ = (counts + self.alpha) / (np.sum(counts) + self.alpha * N_CLASSES)
        return self

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        n = X.shape[0]
        return _normalize_proba(np.tile(self.priors_, (n, 1)))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "model_type": self.name,
            "alpha": self.alpha,
            "priors": [round(float(v), 12) for v in self.priors_],
        }


# ---------------------------------------------------------------------------
# 2. HeuristicRules
# ---------------------------------------------------------------------------
class HeuristicRules(BaseClassifier):
    """Interpretable arithmetic rule baseline as domain-knowledge control."""

    name = "HeuristicRules"

    def __init__(self, primary_prob: float = 0.84) -> None:
        self.primary_prob = float(primary_prob)
        self.feature_idx_: Dict[str, int] = {}

    def fit(
        self, X: np.ndarray, y: np.ndarray, feature_names: Optional[Sequence[str]] = None
    ) -> "HeuristicRules":
        if feature_names is None:
            raise ValueError("HeuristicRules requires feature_names in fit()")
        self.feature_idx_ = {name: i for i, name in enumerate(feature_names)}
        return self

    def _get(self, X: np.ndarray, col: str) -> np.ndarray:
        return X[:, self.feature_idx_[col]]

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        n = X.shape[0]
        rem = (1.0 - self.primary_prob) / float(N_CLASSES - 1)
        probs = np.full((n, N_CLASSES), rem, dtype=np.float64)

        n_targets = self._get(X, "n_targets")
        t_log2_max = self._get(X, "target_log2_max")
        s_log2_max = self._get(X, "seed_log2_max")
        frac_top3 = self._get(X, "target_frac_top_3bits")
        rel_gap_lt1e4 = self._get(X, "rel_gap_lt_1e4_frac")
        t_log2_min = self._get(X, "target_log2_min")
        log_gap_lt001 = self._get(X, "log_gap_lt_001_frac")

        for i in range(n):
            if n_targets[i] <= 5.0 and t_log2_max[i] <= 6.0:
                pred = FAMILY_TO_IDX["tiny"]
            elif s_log2_max[i] >= 6.0:
                pred = FAMILY_TO_IDX["independent"]
            elif frac_top3[i] >= 0.35:
                pred = FAMILY_TO_IDX["mixed"]
            elif rel_gap_lt1e4[i] >= 0.03 or log_gap_lt001[i] >= 0.05:
                pred = FAMILY_TO_IDX["shared"]
            elif t_log2_min[i] <= 20.5:
                pred = FAMILY_TO_IDX["multiplicative"]
            else:
                pred = FAMILY_TO_IDX["shared"]
            probs[i, :] = rem
            probs[i, pred] = self.primary_prob

        return _normalize_proba(probs)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "model_type": self.name,
            "primary_prob": self.primary_prob,
            "rules": [
                "tiny: n_targets <= 5 and target_log2_max <= 6",
                "independent: seed_log2_max >= 6",
                "mixed: target_frac_top_3bits >= 0.35",
                "shared: rel_gap_lt_1e4_frac >= 0.03 or log_gap_lt_001_frac >= 0.05",
                "multiplicative: target_log2_min <= 20.5",
                "default: shared",
            ],
        }


# ---------------------------------------------------------------------------
# 3. LogisticRegression (L2-regularized multinomial softmax, pure NumPy L-BFGS)
# ---------------------------------------------------------------------------
class LogisticRegression(BaseClassifier):
    """L2-regularized multinomial logistic regression with feature standardization."""

    name = "LogisticRegression"

    def __init__(
        self,
        l2_reg: float = 1.0,
        max_iter: int = 200,
        tol: float = 1e-7,
        m_hist: int = 10,
    ) -> None:
        self.l2_reg = float(l2_reg)
        self.max_iter = int(max_iter)
        self.tol = float(tol)
        self.m_hist = int(m_hist)
        self.mean_: Optional[np.ndarray] = None
        self.scale_: Optional[np.ndarray] = None
        self.W_: Optional[np.ndarray] = None
        self.b_: Optional[np.ndarray] = None

    def _standardize(self, X: np.ndarray) -> np.ndarray:
        assert self.mean_ is not None and self.scale_ is not None
        return (X - self.mean_) / self.scale_

    def fit(
        self, X: np.ndarray, y: np.ndarray, feature_names: Optional[Sequence[str]] = None
    ) -> "LogisticRegression":
        n, d = X.shape
        self.mean_ = np.mean(X, axis=0)
        std = np.std(X, axis=0)
        self.scale_ = np.where(std > 1e-12, std, 1.0)
        Xs = self._standardize(X)

        Y_oh = np.zeros((n, N_CLASSES), dtype=np.float64)
        Y_oh[np.arange(n), y] = 1.0

        def unpack(theta: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
            W = theta[: d * N_CLASSES].reshape(d, N_CLASSES)
            b = theta[d * N_CLASSES :]
            return W, b

        def loss_and_grad(theta: np.ndarray) -> Tuple[float, np.ndarray]:
            W, b = unpack(theta)
            logits = Xs @ W + b[None, :]
            probs = _softmax(logits)
            log_p = np.log(np.clip(probs, 1e-15, 1.0))
            ce = -float(np.sum(Y_oh * log_p)) / n
            reg = 0.5 * (self.l2_reg / n) * float(np.sum(W * W))
            diff = (probs - Y_oh) / n
            grad_W = Xs.T @ diff + (self.l2_reg / n) * W
            grad_b = np.sum(diff, axis=0)
            return ce + reg, np.concatenate([grad_W.ravel(), grad_b])

        theta = np.zeros(d * N_CLASSES + N_CLASSES, dtype=np.float64)
        f_val, g_val = loss_and_grad(theta)

        s_hist: List[np.ndarray] = []
        y_hist: List[np.ndarray] = []
        rho_hist: List[float] = []

        for _ in range(self.max_iter):
            if float(np.linalg.norm(g_val, ord=np.inf)) < self.tol:
                break

            # Two-loop L-BFGS direction
            q = g_val.copy()
            alphas = []
            for s_k, y_k, rho_k in zip(
                reversed(s_hist), reversed(y_hist), reversed(rho_hist)
            ):
                a_k = rho_k * float(np.dot(s_k, q))
                alphas.append(a_k)
                q = q - a_k * y_k

            if s_hist:
                sy = float(np.dot(s_hist[-1], y_hist[-1]))
                yy = float(np.dot(y_hist[-1], y_hist[-1]))
                gamma = sy / max(yy, 1e-15)
            else:
                gamma = 1.0
            r = gamma * q

            for s_k, y_k, rho_k, a_k in zip(
                s_hist, y_hist, rho_hist, reversed(alphas)
            ):
                beta = rho_k * float(np.dot(y_k, r))
                r = r + s_k * (a_k - beta)

            direction = -r
            dir_deriv = float(np.dot(g_val, direction))
            if dir_deriv >= 0.0:
                direction = -g_val
                dir_deriv = float(np.dot(g_val, direction))
                s_hist.clear()
                y_hist.clear()
                rho_hist.clear()

            # Armijo backtracking line search
            step = 1.0
            c1 = 1e-4
            accepted = False
            for _ls in range(30):
                theta_new = theta + step * direction
                f_new, g_new = loss_and_grad(theta_new)
                if f_new <= f_val + c1 * step * dir_deriv:
                    accepted = True
                    break
                step *= 0.5

            if not accepted:
                break

            s_vec = theta_new - theta
            y_vec = g_new - g_val
            sy = float(np.dot(s_vec, y_vec))
            if sy > 1e-12:
                if len(s_hist) >= self.m_hist:
                    s_hist.pop(0)
                    y_hist.pop(0)
                    rho_hist.pop(0)
                s_hist.append(s_vec)
                y_hist.append(y_vec)
                rho_hist.append(1.0 / sy)

            theta, f_val, g_val = theta_new, f_new, g_new

        self.W_, self.b_ = unpack(theta)
        return self

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        assert self.W_ is not None and self.b_ is not None
        Xs = self._standardize(X)
        return _softmax(Xs @ self.W_ + self.b_[None, :])

    def to_dict(self) -> Dict[str, Any]:
        assert self.W_ is not None and self.b_ is not None
        assert self.mean_ is not None and self.scale_ is not None
        return {
            "model_type": self.name,
            "l2_reg": self.l2_reg,
            "mean": [round(float(v), 10) for v in self.mean_],
            "scale": [round(float(v), 10) for v in self.scale_],
            "W": [[round(float(v), 10) for v in row] for row in self.W_],
            "b": [round(float(v), 10) for v in self.b_],
        }


# ---------------------------------------------------------------------------
# 4. RandomForest (pure NumPy ensemble of Gini decision trees)
# ---------------------------------------------------------------------------
class _GiniTree:
    def __init__(
        self,
        max_depth: int,
        min_samples_leaf: int,
        max_features: int,
        rng: np.random.Generator,
    ) -> None:
        self.max_depth = max_depth
        self.min_samples_leaf = min_samples_leaf
        self.max_features = max_features
        self.rng = rng
        self.root_: Dict[str, Any] = {}

    def _gini(self, counts: np.ndarray, total: float) -> float:
        if total <= 0.0:
            return 0.0
        p = counts / total
        return 1.0 - float(np.sum(p * p))

    def _build(self, X: np.ndarray, y: np.ndarray, depth: int) -> Dict[str, Any]:
        n, d = X.shape
        counts = np.bincount(y, minlength=N_CLASSES).astype(np.float64)
        probs = counts / max(float(n), 1.0)

        if (
            depth >= self.max_depth
            or n < 2 * self.min_samples_leaf
            or int(np.count_nonzero(counts)) <= 1
        ):
            return {"leaf": True, "probs": probs}

        parent_gini = self._gini(counts, float(n))
        feat_indices = self.rng.choice(d, size=min(self.max_features, d), replace=False)

        best_gain = 0.0
        best_feat = -1
        best_thresh = 0.0

        for f in feat_indices:
            vals = X[:, f]
            order = np.argsort(vals, kind="mergesort")
            vals_s = vals[order]
            y_s = y[order]

            if vals_s[-1] - vals_s[0] <= 1e-12:
                continue

            left_counts = np.zeros(N_CLASSES, dtype=np.float64)
            right_counts = counts.copy()

            for i in range(n - 1):
                c = y_s[i]
                left_counts[c] += 1.0
                right_counts[c] -= 1.0
                n_left = i + 1
                n_right = n - n_left

                if n_left < self.min_samples_leaf or n_right < self.min_samples_leaf:
                    continue
                if vals_s[i + 1] - vals_s[i] <= 1e-12:
                    continue

                g_left = self._gini(left_counts, float(n_left))
                g_right = self._gini(right_counts, float(n_right))
                weighted = (n_left * g_left + n_right * g_right) / float(n)
                gain = parent_gini - weighted
                if gain > best_gain + 1e-12:
                    best_gain = gain
                    best_feat = int(f)
                    best_thresh = 0.5 * (float(vals_s[i]) + float(vals_s[i + 1]))

        if best_feat == -1:
            return {"leaf": True, "probs": probs}

        left_mask = X[:, best_feat] <= best_thresh
        return {
            "leaf": False,
            "feat": best_feat,
            "thresh": best_thresh,
            "left": self._build(X[left_mask], y[left_mask], depth + 1),
            "right": self._build(X[~left_mask], y[~left_mask], depth + 1),
        }

    def fit(self, X: np.ndarray, y: np.ndarray) -> "_GiniTree":
        self.root_ = self._build(X, y, 0)
        return self

    def _predict_one(self, x: np.ndarray, node: Dict[str, Any]) -> np.ndarray:
        while not node["leaf"]:
            if x[node["feat"]] <= node["thresh"]:
                node = node["left"]
            else:
                node = node["right"]
        return node["probs"]

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        out = np.empty((X.shape[0], N_CLASSES), dtype=np.float64)
        for i in range(X.shape[0]):
            out[i] = self._predict_one(X[i], self.root_)
        return out

    def to_dict(self) -> Dict[str, Any]:
        def _ser(node: Dict[str, Any]) -> Dict[str, Any]:
            if node["leaf"]:
                return {"l": 1, "p": [round(float(v), 8) for v in node["probs"]]}
            return {
                "l": 0,
                "f": int(node["feat"]),
                "t": round(float(node["thresh"]), 10),
                "L": _ser(node["left"]),
                "R": _ser(node["right"]),
            }

        return _ser(self.root_)


class RandomForest(BaseClassifier):
    """Pure NumPy Random Forest classifier with Gini impurity & bootstrap sampling."""

    name = "RandomForest"

    def __init__(
        self,
        n_estimators: int = 120,
        max_depth: int = 6,
        min_samples_leaf: int = 2,
        seed: int = 42,
    ) -> None:
        self.n_estimators = int(n_estimators)
        self.max_depth = int(max_depth)
        self.min_samples_leaf = int(min_samples_leaf)
        self.seed = int(seed)
        self.trees_: List[_GiniTree] = []

    def fit(
        self, X: np.ndarray, y: np.ndarray, feature_names: Optional[Sequence[str]] = None
    ) -> "RandomForest":
        n, d = X.shape
        max_features = max(1, int(round(np.sqrt(d))))
        rng = np.random.default_rng(self.seed)
        self.trees_ = []
        for _ in range(self.n_estimators):
            boot_idx = rng.integers(0, n, size=n)
            tree = _GiniTree(
                max_depth=self.max_depth,
                min_samples_leaf=self.min_samples_leaf,
                max_features=max_features,
                rng=rng,
            ).fit(X[boot_idx], y[boot_idx])
            self.trees_.append(tree)
        return self

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        accum = np.zeros((X.shape[0], N_CLASSES), dtype=np.float64)
        for tree in self.trees_:
            accum += tree.predict_proba(X)
        return _normalize_proba(accum / float(max(len(self.trees_), 1)))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "model_type": self.name,
            "n_estimators": self.n_estimators,
            "max_depth": self.max_depth,
            "min_samples_leaf": self.min_samples_leaf,
            "seed": self.seed,
            "trees": [t.to_dict() for t in self.trees_],
        }


# ---------------------------------------------------------------------------
# 5. HistGradientBoosting (pure NumPy multiclass GBDT with histogram splits)
# ---------------------------------------------------------------------------
class _HistRegTree:
    """Shallow Newton-step regression tree using quantile-binned thresholds."""

    def __init__(
        self,
        max_depth: int,
        min_samples_leaf: int,
        l2_reg: float,
    ) -> None:
        self.max_depth = max_depth
        self.min_samples_leaf = min_samples_leaf
        self.l2_reg = l2_reg
        self.root_: Dict[str, Any] = {}

    def _leaf_value(self, g: np.ndarray, h: np.ndarray) -> float:
        return -float(np.sum(g)) / (float(np.sum(h)) + self.l2_reg)

    def _build(
        self,
        X_bins: np.ndarray,
        bin_edges: List[np.ndarray],
        g: np.ndarray,
        h: np.ndarray,
        indices: np.ndarray,
        depth: int,
    ) -> Dict[str, Any]:
        g_sub = g[indices]
        h_sub = h[indices]
        n = len(indices)
        val = self._leaf_value(g_sub, h_sub)

        if depth >= self.max_depth or n < 2 * self.min_samples_leaf:
            return {"leaf": True, "val": val}

        G_tot = float(np.sum(g_sub))
        H_tot = float(np.sum(h_sub))
        parent_score = (G_tot * G_tot) / (H_tot + self.l2_reg)

        best_gain = 1e-7
        best_feat = -1
        best_bin = -1

        n_features = X_bins.shape[1]
        for f in range(n_features):
            edges = bin_edges[f]
            n_bins = len(edges) + 1
            if n_bins <= 1:
                continue
            b_col = X_bins[indices, f]
            g_hist = np.bincount(b_col, weights=g_sub, minlength=n_bins)
            h_hist = np.bincount(b_col, weights=h_sub, minlength=n_bins)
            c_hist = np.bincount(b_col, minlength=n_bins)

            G_left = 0.0
            H_left = 0.0
            C_left = 0
            for b in range(n_bins - 1):
                G_left += float(g_hist[b])
                H_left += float(h_hist[b])
                C_left += int(c_hist[b])
                C_right = n - C_left
                if C_left < self.min_samples_leaf or C_right < self.min_samples_leaf:
                    continue
                G_right = G_tot - G_left
                H_right = H_tot - H_left
                gain = (
                    (G_left * G_left) / (H_left + self.l2_reg)
                    + (G_right * G_right) / (H_right + self.l2_reg)
                    - parent_score
                )
                if gain > best_gain:
                    best_gain = gain
                    best_feat = f
                    best_bin = b

        if best_feat == -1:
            return {"leaf": True, "val": val}

        thresh = float(bin_edges[best_feat][best_bin])
        left_mask = X_bins[indices, best_feat] <= best_bin
        return {
            "leaf": False,
            "feat": best_feat,
            "thresh": thresh,
            "left": self._build(
                X_bins, bin_edges, g, h, indices[left_mask], depth + 1
            ),
            "right": self._build(
                X_bins, bin_edges, g, h, indices[~left_mask], depth + 1
            ),
        }

    def fit(
        self,
        X_bins: np.ndarray,
        bin_edges: List[np.ndarray],
        g: np.ndarray,
        h: np.ndarray,
        indices: np.ndarray,
    ) -> "_HistRegTree":
        self.root_ = self._build(X_bins, bin_edges, g, h, indices, 0)
        return self

    def predict(self, X: np.ndarray) -> np.ndarray:
        out = np.empty(X.shape[0], dtype=np.float64)
        for i in range(X.shape[0]):
            node = self.root_
            x = X[i]
            while not node["leaf"]:
                if x[node["feat"]] <= node["thresh"]:
                    node = node["left"]
                else:
                    node = node["right"]
            out[i] = node["val"]
        return out

    def to_dict(self) -> Dict[str, Any]:
        def _ser(node: Dict[str, Any]) -> Dict[str, Any]:
            if node["leaf"]:
                return {"l": 1, "v": round(float(node["val"]), 10)}
            return {
                "l": 0,
                "f": int(node["feat"]),
                "t": round(float(node["thresh"]), 10),
                "L": _ser(node["left"]),
                "R": _ser(node["right"]),
            }

        return _ser(self.root_)


class HistGradientBoosting(BaseClassifier):
    """Pure NumPy multiclass Histogram Gradient Boosted Decision Trees."""

    name = "HistGradientBoosting"

    def __init__(
        self,
        n_estimators: int = 80,
        learning_rate: float = 0.08,
        max_depth: int = 3,
        min_samples_leaf: int = 4,
        l2_reg: float = 2.0,
        max_bins: int = 32,
        subsample: float = 0.8,
        seed: int = 42,
    ) -> None:
        self.n_estimators = int(n_estimators)
        self.learning_rate = float(learning_rate)
        self.max_depth = int(max_depth)
        self.min_samples_leaf = int(min_samples_leaf)
        self.l2_reg = float(l2_reg)
        self.max_bins = int(max_bins)
        self.subsample = float(subsample)
        self.seed = int(seed)
        self.init_logits_: np.ndarray = np.zeros(N_CLASSES, dtype=np.float64)
        self.trees_: List[List[_HistRegTree]] = []

    def fit(
        self, X: np.ndarray, y: np.ndarray, feature_names: Optional[Sequence[str]] = None
    ) -> "HistGradientBoosting":
        n, d = X.shape
        rng = np.random.default_rng(self.seed)

        # Build quantile bin edges per feature
        bin_edges: List[np.ndarray] = []
        X_bins = np.zeros((n, d), dtype=np.int32)
        qs = np.linspace(0.0, 100.0, self.max_bins + 1)[1:-1]
        for f in range(d):
            col = X[:, f]
            uniq = np.unique(col)
            if len(uniq) <= 1:
                edges = np.array([], dtype=np.float64)
            elif len(uniq) <= self.max_bins:
                edges = 0.5 * (uniq[:-1] + uniq[1:])
            else:
                edges = np.unique(np.percentile(col, qs))
            bin_edges.append(edges)
            if len(edges) > 0:
                X_bins[:, f] = np.searchsorted(edges, col, side="right")

        counts = np.bincount(y, minlength=N_CLASSES).astype(np.float64)
        priors = (counts + 1e-3) / (float(n) + 1e-3 * N_CLASSES)
        self.init_logits_ = np.log(priors)
        F = np.tile(self.init_logits_, (n, 1))

        Y_oh = np.zeros((n, N_CLASSES), dtype=np.float64)
        Y_oh[np.arange(n), y] = 1.0

        sub_n = max(2 * self.min_samples_leaf, int(round(self.subsample * n)))
        self.trees_ = []

        for _ in range(self.n_estimators):
            probs = _softmax(F)
            round_trees: List[_HistRegTree] = []
            if sub_n < n:
                idx = rng.choice(n, size=sub_n, replace=False)
            else:
                idx = np.arange(n)

            for k in range(N_CLASSES):
                g_k = probs[:, k] - Y_oh[:, k]
                h_k = np.maximum(probs[:, k] * (1.0 - probs[:, k]), 1e-6)
                tree = _HistRegTree(
                    max_depth=self.max_depth,
                    min_samples_leaf=self.min_samples_leaf,
                    l2_reg=self.l2_reg,
                ).fit(X_bins, bin_edges, g_k, h_k, idx)
                F[:, k] += self.learning_rate * tree.predict(X)
                round_trees.append(tree)
            self.trees_.append(round_trees)

        return self

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        F = np.tile(self.init_logits_, (X.shape[0], 1))
        for round_trees in self.trees_:
            for k, tree in enumerate(round_trees):
                F[:, k] += self.learning_rate * tree.predict(X)
        return _softmax(F)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "model_type": self.name,
            "n_estimators": self.n_estimators,
            "learning_rate": self.learning_rate,
            "max_depth": self.max_depth,
            "min_samples_leaf": self.min_samples_leaf,
            "l2_reg": self.l2_reg,
            "max_bins": self.max_bins,
            "subsample": self.subsample,
            "seed": self.seed,
            "init_logits": [round(float(v), 10) for v in self.init_logits_],
            "trees": [[t.to_dict() for t in rt] for rt in self.trees_],
        }


def build_all_models(seed: int = 42) -> List[BaseClassifier]:
    return [
        DummyClassifier(),
        HeuristicRules(),
        LogisticRegression(l2_reg=1.0, max_iter=200),
        RandomForest(n_estimators=120, max_depth=6, min_samples_leaf=2, seed=seed),
        HistGradientBoosting(
            n_estimators=80,
            learning_rate=0.08,
            max_depth=3,
            min_samples_leaf=4,
            l2_reg=2.0,
            max_bins=32,
            subsample=0.8,
            seed=seed,
        ),
    ]

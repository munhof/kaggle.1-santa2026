"""Independent auditing, validation, and portfolio consolidation suite for Santa 2026 G11.

STRICT RULE: This module is validation- and auditing-only. It never modifies any
search algorithm, baseline file, or frozen frontier.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import subprocess
import sys
from collections import defaultdict, deque
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[5]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from elf_calculator.constructors.elf_baselines import (
    MAX_BYTES,
    MAX_STEPS,
    Puzzle,
    validate as baseline_validate,
)

NUM_REGISTERS = 48
ALLOWED_OPS = ("+", "-", "*", "/")
EXCLUDED_SOURCE = "tkm2261"
EXPECTED_EXCLUDED_COUNT = 36
FORBIDDEN_FEATURE_COLUMNS = frozenset({"family", "design_tier", "lower_bound"})
WITNESS_LEAKAGE_KEYS = frozenset(
    {
        "witness",
        "witness_shorter",
        "witness_program",
        "witness_dag",
        "witness_producers",
        "witness_steps",
    }
)


def sha256_file(path: str | Path) -> str:
    """Compute SHA-256 hex digest of a file."""
    p = Path(path)
    h = hashlib.sha256()
    with p.open("rb") as fp:
        for chunk in iter(lambda: fp.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _resolve_path(path: str | Path, base_dir: Path | None = None) -> Path:
    """Resolve an absolute or relative path against base_dir or repository ROOT."""
    p = Path(path)
    if p.is_absolute():
        return p
    if base_dir is not None and (base_dir / p).exists():
        return (base_dir / p).resolve()
    if p.exists():
        return p.resolve()
    return (ROOT / p).resolve()


def _check_puzzle_spec(puzzle: Puzzle) -> None:
    if not isinstance(puzzle, Puzzle):
        raise ValueError("Expected Puzzle instance")
    if type(puzzle.registers) is not int or puzzle.registers != NUM_REGISTERS:
        raise ValueError(f"Expected {NUM_REGISTERS} registers, got {puzzle.registers!r}")
    if not (1 <= len(puzzle.starting_values) <= NUM_REGISTERS):
        raise ValueError("Invalid starting_values count")
    if type(puzzle.value_limit) is not int or puzzle.value_limit < 1:
        raise ValueError("Invalid value_limit")
    if not puzzle.targets:
        raise ValueError("Empty targets list")
    for x in puzzle.starting_values:
        if type(x) is not int or not (1 <= x <= puzzle.value_limit):
            raise ValueError(f"Invalid starting value: {x!r}")
    for x in puzzle.targets:
        if type(x) is not int or not (1 <= x <= puzzle.value_limit):
            raise ValueError(f"Invalid target value: {x!r}")


# ---------------------------------------------------------------------------
# 1. Independent DAG validation
# ---------------------------------------------------------------------------


def validate_dag_independent(
    puzzle: Puzzle,
    producers: dict[int, tuple[str, int, int] | list[Any]],
) -> dict[str, Any]:
    """Independently validate a value DAG without trusting synthesizer metadata.

    Checks:
      - Exact integer arithmetic (+, -, *, /).
      - 1 <= v <= value_limit for every produced value and operand.
      - Strictly positive subtraction (a - b >= 1).
      - Exact division (b != 0 and a % b == 0).
      - No free/unanchored values (every operand is a starting value or in producers).
      - No redefinition of starting values.
      - Strict acyclicity verified via Kahn's topological sort algorithm.
      - 100% coverage of puzzle.targets.
    """
    _check_puzzle_spec(puzzle)
    if not isinstance(producers, dict):
        raise ValueError("producers must be a dict mapping int value -> (op, a, b)")

    seeds = set(puzzle.starting_values)
    normalized: dict[int, tuple[str, int, int]] = {}

    for raw_v, rule in producers.items():
        if type(raw_v) is not int:
            raise ValueError(f"Producer key must be int, got {raw_v!r}")
        v = raw_v
        if not (1 <= v <= puzzle.value_limit):
            raise ValueError(f"Produced value out of bounds [1, {puzzle.value_limit}]: {v}")
        if v in seeds:
            raise ValueError(f"Producer cannot redefine starting value {v}")
        if not isinstance(rule, (tuple, list)) or len(rule) != 3:
            raise ValueError(f"Malformed producer rule for {v}: {rule!r}")
        op, a, b = rule
        if op not in ALLOWED_OPS:
            raise ValueError(f"Invalid operator for value {v}: {op!r}")
        if type(a) is not int or type(b) is not int:
            raise ValueError(f"Non-integer operands for value {v}: ({a!r}, {b!r})")
        if not (1 <= a <= puzzle.value_limit) or not (1 <= b <= puzzle.value_limit):
            raise ValueError(
                f"Operand out of bounds [1, {puzzle.value_limit}] for value {v}: ({a}, {b})"
            )

        if op == "+":
            expected = a + b
        elif op == "-":
            expected = a - b
            if expected <= 0:
                raise ValueError(f"Non-positive subtraction for value {v}: {a} - {b} = {expected}")
        elif op == "*":
            expected = a * b
        else:  # op == "/"
            if b == 0 or a % b != 0:
                raise ValueError(f"Non-exact division for value {v}: {a} / {b}")
            expected = a // b

        if not (1 <= expected <= puzzle.value_limit):
            raise ValueError(
                f"Arithmetic result out of bounds [1, {puzzle.value_limit}] for value {v}: {expected}"
            )
        if expected != v:
            raise ValueError(
                f"Arithmetic mismatch for value {v}: {a} {op} {b} = {expected} != {v}"
            )
        normalized[v] = (op, a, b)

    # Check anchoring (no free/unanchored operands).
    known = seeds | set(normalized.keys())
    for v, (_, a, b) in normalized.items():
        if a not in known:
            raise ValueError(f"Unanchored/free operand {a} required by produced value {v}")
        if b not in known:
            raise ValueError(f"Unanchored/free operand {b} required by produced value {v}")

    # Strict acyclicity check via Kahn's algorithm.
    adj: dict[int, set[int]] = defaultdict(set)
    indeg: dict[int, int] = {node: 0 for node in known}
    for v, (_, a, b) in normalized.items():
        for src in (a, b):
            if v not in adj[src]:
                adj[src].add(v)
                indeg[v] += 1

    queue = deque(sorted(node for node, deg in indeg.items() if deg == 0))
    topo_order: list[int] = []
    while queue:
        cur = queue.popleft()
        topo_order.append(cur)
        for nxt in sorted(adj[cur]):
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                queue.append(nxt)

    if len(topo_order) != len(known):
        cyclic = sorted(known - set(topo_order))
        raise ValueError(f"Cycle detected in DAG involving value(s): {cyclic[:10]}")

    # Check 100% target coverage.
    target_set = set(puzzle.targets)
    missing = sorted(target_set - known)
    if missing:
        raise ValueError(f"Missing target(s) in DAG: {missing[:10]}")

    # Compute live producer subset reachable backward from targets.
    live: set[int] = set()
    stack = [t for t in target_set if t in normalized]
    while stack:
        cur = stack.pop()
        if cur in live:
            continue
        live.add(cur)
        _, a, b = normalized[cur]
        if a in normalized and a not in live:
            stack.append(a)
        if b in normalized and b not in live:
            stack.append(b)

    return {
        "id": puzzle.id,
        "valid": True,
        "dag_size": len(normalized),
        "live_dag_size": len(live),
        "covered_targets": len(target_set),
        "topological_order": [v for v in topo_order if v in normalized],
    }


# ---------------------------------------------------------------------------
# 2. Independent 48-register program validation
# ---------------------------------------------------------------------------


def validate_program_independent(
    puzzle: Puzzle,
    program: list[list[Any]] | str,
) -> dict[str, Any]:
    """Independent 48-register replay from scratch + cross-check with elf_baselines.validate.

    Checks:
      - Register bounds 0..47, initialized source operands.
      - Instruction count <= 4096.
      - UTF-8 byte length <= 131072.
      - Positive values 1 <= v <= value_limit.
      - Exact +, -, *, / (strictly positive subtraction, zero-remainder division).
      - Historical coverage of all puzzle targets.
      - Agreement with elf_calculator.constructors.elf_baselines.validate.
    """
    _check_puzzle_spec(puzzle)

    if isinstance(program, str):
        raw_bytes = len(program.encode("utf-8"))
        if raw_bytes > MAX_BYTES:
            raise ValueError(f"Program string exceeds {MAX_BYTES} UTF-8 bytes ({raw_bytes})")
        try:
            parsed = json.loads(program)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON program: {exc}") from exc
    else:
        parsed = program
        raw_bytes = None

    if not isinstance(parsed, list):
        raise ValueError("Program must be a list of instructions")
    if len(parsed) > MAX_STEPS:
        raise ValueError(f"Program exceeds {MAX_STEPS} instructions ({len(parsed)})")

    encoded = json.dumps(parsed, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    byte_len = len(encoded)
    if byte_len > MAX_BYTES:
        raise ValueError(f"Encoded program exceeds {MAX_BYTES} UTF-8 bytes ({byte_len})")

    regs: list[int | None] = list(puzzle.starting_values) + [None] * (
        NUM_REGISTERS - len(puzzle.starting_values)
    )
    target_set = set(puzzle.targets)
    covered = set(puzzle.starting_values) & target_set

    for step, instr in enumerate(parsed, start=1):
        if not isinstance(instr, list) or len(instr) != 4:
            raise ValueError(f"Malformed instruction at step {step}: {instr!r}")
        op, i, j, d = instr
        if op not in ALLOWED_OPS:
            raise ValueError(f"Invalid operator at step {step}: {op!r}")
        for idx_name, idx_val in (("src1", i), ("src2", j), ("dst", d)):
            if type(idx_val) is not int or not (0 <= idx_val < NUM_REGISTERS):
                raise ValueError(
                    f"Register {idx_name} out of range 0..{NUM_REGISTERS - 1} "
                    f"at step {step}: {idx_val!r}"
                )
        a = regs[i]
        b = regs[j]
        if a is None or b is None:
            raise ValueError(
                f"Uninitialized source register at step {step}: i={i} ({a}), j={j} ({b})"
            )

        if op == "+":
            val = a + b
        elif op == "-":
            val = a - b
            if val <= 0:
                raise ValueError(f"Non-positive subtraction at step {step}: {a} - {b} = {val}")
        elif op == "*":
            val = a * b
        else:  # op == "/"
            if b == 0 or a % b != 0:
                raise ValueError(f"Non-exact division at step {step}: {a} / {b}")
            val = a // b

        if not (1 <= val <= puzzle.value_limit):
            raise ValueError(
                f"Value out of bounds [1, {puzzle.value_limit}] at step {step}: {val}"
            )
        regs[d] = val
        if val in target_set:
            covered.add(val)

    missing = sorted(target_set - covered)
    if missing:
        raise ValueError(f"Missing target(s): {missing[:10]}")

    # Cross-check against official baseline validator.
    ref = baseline_validate(puzzle, parsed)
    if not ref.get("valid") or ref.get("steps") != len(parsed) or ref.get("covered") != len(covered):
        raise ValueError(f"Cross-check disagreement with elf_baselines.validate: {ref}")

    return {
        "id": puzzle.id,
        "steps": len(parsed),
        "bytes": raw_bytes if raw_bytes is not None else byte_len,
        "covered": len(covered),
        "valid": True,
        "sha256": hashlib.sha256(encoded).hexdigest(),
    }


# ---------------------------------------------------------------------------
# 3. Provenance audit
# ---------------------------------------------------------------------------


def _load_tkm2261_ids(sources_csv: str | Path) -> tuple[Path, set[str]]:
    path = _resolve_path(sources_csv)
    if not path.is_file():
        raise ValueError(f"sources.csv not found: {path}")
    with path.open(newline="", encoding="utf-8") as fp:
        rows = list(csv.DictReader(fp))
    excluded = {row["id"] for row in rows if row.get("source") == EXCLUDED_SOURCE}
    if len(excluded) != EXPECTED_EXCLUDED_COUNT:
        raise ValueError(
            f"Expected {EXPECTED_EXCLUDED_COUNT} {EXCLUDED_SOURCE} IDs in {path}, "
            f"found {len(excluded)}"
        )
    return path, excluded


def audit_provenance(
    puzzle_ids: Iterable[str],
    sources_csv: str | Path = "reports/public_frontier_128182/sources.csv",
) -> dict[str, Any]:
    """Verify 0 overlap with the 36 excluded tkm2261 IDs and verify len(tkm2261) == 36."""
    if isinstance(puzzle_ids, (str, bytes)):
        raise ValueError("puzzle_ids must be an iterable of ID strings, not a single string")
    id_list = list(puzzle_ids)
    for pid in id_list:
        if not isinstance(pid, str):
            raise ValueError(f"Expected string puzzle ID, got {pid!r}")

    sources_path, excluded = _load_tkm2261_ids(sources_csv)
    id_set = set(id_list)
    overlap = sorted(id_set & excluded)
    if overlap:
        raise ValueError(
            f"Excluded {EXCLUDED_SOURCE} ID(s) detected ({len(overlap)}): {overlap}"
        )

    return {
        "clean": True,
        "checked_count": len(id_list),
        "unique_checked_count": len(id_set),
        "excluded_source": EXCLUDED_SOURCE,
        "excluded_count": len(excluded),
        "overlap": [],
        "sources_csv": str(sources_path),
        "sources_sha256": sha256_file(sources_path),
    }


# ---------------------------------------------------------------------------
# 4. Classification audit
# ---------------------------------------------------------------------------


def _collect_feature_names_from_json(obj: Any) -> list[str]:
    found: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("feature_names", "features", "feature_columns") and isinstance(v, list):
                if all(isinstance(x, str) for x in v):
                    found.extend(v)
            else:
                found.extend(_collect_feature_names_from_json(v))
    elif isinstance(obj, list):
        for item in obj:
            found.extend(_collect_feature_names_from_json(item))
    return found


def _compute_metrics_from_confusion_matrix(
    cm: dict[str, dict[str, int]],
) -> dict[str, Any]:
    classes = sorted(set(cm.keys()) | {pred for row in cm.values() for pred in row.keys()})
    total = sum(int(count) for row in cm.values() for count in row.values())
    if total <= 0:
        raise ValueError("Confusion matrix has zero total count")
    correct = sum(int(cm.get(c, {}).get(c, 0)) for c in classes)
    accuracy = correct / total

    per_class: dict[str, dict[str, float | int]] = {}
    recalls: list[float] = []
    f1s: list[float] = []
    weighted_f1_num = 0.0

    for c in classes:
        tp = int(cm.get(c, {}).get(c, 0))
        support = sum(int(v) for v in cm.get(c, {}).values())
        pred_total = sum(int(cm.get(t, {}).get(c, 0)) for t in classes)
        precision = tp / pred_total if pred_total > 0 else 0.0
        recall = tp / support if support > 0 else 0.0
        f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
        per_class[c] = {
            "support": support,
            "precision": precision,
            "recall": recall,
            "f1": f1,
        }
        recalls.append(recall)
        f1s.append(f1)
        weighted_f1_num += f1 * support

    return {
        "total": total,
        "correct": correct,
        "accuracy": accuracy,
        "balanced_accuracy": sum(recalls) / len(classes) if classes else 0.0,
        "macro_f1": sum(f1s) / len(classes) if classes else 0.0,
        "weighted_f1": weighted_f1_num / total,
        "per_class": per_class,
    }


def _extract_confusion_matrix(obj: Any) -> dict[str, dict[str, int]] | None:
    if not isinstance(obj, dict):
        return None
    if "confusion_matrix" in obj:
        raw_cm = obj["confusion_matrix"]
        if isinstance(raw_cm, dict):
            cm: dict[str, dict[str, int]] = {}
            for t_cls, row in raw_cm.items():
                if not isinstance(row, dict):
                    return None
                cm[str(t_cls)] = {str(p_cls): int(cnt) for p_cls, cnt in row.items()}
            return cm
        if isinstance(raw_cm, list) and raw_cm and isinstance(raw_cm[0], list):
            labels = obj.get("classes") or obj.get("labels") or obj.get("class_names")
            if isinstance(labels, list) and len(labels) == len(raw_cm):
                cm = {}
                for i, t_cls in enumerate(labels):
                    cm[str(t_cls)] = {
                        str(labels[j]): int(raw_cm[i][j]) for j in range(len(labels))
                    }
                return cm
    return None


def audit_classification(
    classification_dir: str | Path,
    practice_csv: str | Path = "practice_puzzles.csv",
    scored_csv: str | Path = "experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_puzzles.csv",
    *,
    sources_csv: str | Path = "reports/public_frontier_128182/sources.csv",
) -> dict[str, Any]:
    """Audit G11 A1 classification outputs for leakage, calibration format, provenance, and CV metrics."""
    cdir = _resolve_path(classification_dir)
    if not cdir.is_dir():
        raise ValueError(f"Classification directory not found: {cdir}")

    practice_path = _resolve_path(practice_csv)
    scored_path = _resolve_path(scored_csv)
    if not practice_path.is_file():
        raise ValueError(f"practice_csv not found: {practice_path}")
    if not scored_path.is_file():
        raise ValueError(f"scored_csv not found: {scored_path}")

    with practice_path.open(newline="", encoding="utf-8") as fp:
        practice_rows = list(csv.DictReader(fp))
    practice_families = {r["id"]: r["family"] for r in practice_rows if "family" in r}

    with scored_path.open(newline="", encoding="utf-8") as fp:
        scored_ids = [r["id"] for r in csv.DictReader(fp)]
    expected_scored_set = set(scored_ids)

    # 1. Check all JSONs and feature CSVs for forbidden leakage columns.
    checked_feature_names: set[str] = set()
    checked_feature_sources: list[str] = []
    recomputed_cv: dict[str, Any] = {}

    for jpath in sorted(cdir.glob("*.json")):
        data = json.loads(jpath.read_text(encoding="utf-8"))
        fnames = _collect_feature_names_from_json(data)
        if fnames:
            checked_feature_sources.append(jpath.name)
            checked_feature_names.update(fnames)

        # Independently recompute CV metrics from confusion matrix if present.
        cm = _extract_confusion_matrix(data)
        if cm is not None:
            metrics = _compute_metrics_from_confusion_matrix(cm)
            recomputed_cv[jpath.name] = metrics
            for metric_key in ("accuracy", "macro_f1", "balanced_accuracy", "weighted_f1"):
                if metric_key in data and isinstance(data[metric_key], (int, float)):
                    reported = float(data[metric_key])
                    actual = float(metrics[metric_key])
                    if abs(reported - actual) > 1e-4:
                        raise ValueError(
                            f"CV {metric_key} mismatch in {jpath.name}: "
                            f"reported {reported}, recomputed {actual}"
                        )

    for fcsv in sorted(cdir.glob("*feature*.csv")):
        with fcsv.open(newline="", encoding="utf-8") as fp:
            reader = csv.DictReader(fp)
            if reader.fieldnames:
                cols = [c for c in reader.fieldnames if c != "id"]
                checked_feature_sources.append(fcsv.name)
                checked_feature_names.update(cols)

    forbidden_found = sorted(
        name for name in checked_feature_names if name.strip().lower() in FORBIDDEN_FEATURE_COLUMNS
    )
    if forbidden_found:
        raise ValueError(
            f"Forbidden target/leakage column(s) found in feature names: {forbidden_found}"
        )

    # 2. Check fold/OOF predictions CSV if present.
    for pred_name in ("cv_predictions.csv", "oof_predictions.csv", "fold_predictions.csv"):
        pred_path = cdir / pred_name
        if pred_path.is_file():
            with pred_path.open(newline="", encoding="utf-8") as fp:
                oof_rows = list(csv.DictReader(fp))
            if oof_rows:
                cm_oof: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
                for r in oof_rows:
                    true_lbl = r.get("true_family") or r.get("family") or r.get("y_true")
                    pred_lbl = r.get("predicted_family") or r.get("y_pred")
                    if true_lbl is None or pred_lbl is None:
                        raise ValueError(f"Missing true/predicted family columns in {pred_name}")
                    if "id" in r and r["id"] in practice_families:
                        if practice_families[r["id"]] != true_lbl:
                            raise ValueError(
                                f"True label mismatch in {pred_name} for {r['id']}: "
                                f"expected {practice_families[r['id']]}, got {true_lbl}"
                            )
                    cm_oof[true_lbl][pred_lbl] += 1
                recomputed_cv[pred_name] = _compute_metrics_from_confusion_matrix(
                    {k: dict(v) for k, v in cm_oof.items()}
                )

    # 3. Validate scored_predictions.csv.
    scored_pred_path = cdir / "scored_predictions.csv"
    if not scored_pred_path.is_file():
        raise ValueError(f"scored_predictions.csv not found in {cdir}")

    with scored_pred_path.open(newline="", encoding="utf-8") as fp:
        reader = csv.DictReader(fp)
        fieldnames = reader.fieldnames or []
        id_col = "puzzle_id" if "puzzle_id" in fieldnames else "id"
        required_cols = {id_col, "predicted_family", "confidence", "model_hash", "feature_hash"}
        missing_cols = sorted(required_cols - set(fieldnames))
        if missing_cols:
            raise ValueError(f"scored_predictions.csv missing required columns: {missing_cols}")
        prob_cols = [c for c in fieldnames if c.startswith("p_")]
        if len(prob_cols) < 2:
            raise ValueError(
                f"scored_predictions.csv must contain at least 2 p_* probability columns, got {prob_cols}"
            )
        rows = list(reader)

    pred_ids = [r[id_col] for r in rows]
    if len(pred_ids) != len(set(pred_ids)):
        raise ValueError("Duplicate IDs found in scored_predictions.csv")

    prov = audit_provenance(pred_ids, sources_csv=sources_csv)

    if set(pred_ids) != expected_scored_set:
        missing_ids = sorted(expected_scored_set - set(pred_ids))
        extra_ids = sorted(set(pred_ids) - expected_scored_set)
        raise ValueError(
            f"scored_predictions.csv ID coverage mismatch: "
            f"missing={missing_ids[:5]} ({len(missing_ids)}), extra={extra_ids[:5]} ({len(extra_ids)})"
        )
    if len(pred_ids) != 97 and len(expected_scored_set) == 97:
        raise ValueError(f"Expected 97 eligible scored IDs, got {len(pred_ids)}")

    for idx, row in enumerate(rows, start=1):
        pid = row[id_col]
        model_hash = (row.get("model_hash") or "").strip()
        feature_hash = (row.get("feature_hash") or "").strip()
        if not model_hash:
            raise ValueError(f"Empty model_hash at row {idx} ({pid})")
        if not feature_hash:
            raise ValueError(f"Empty feature_hash at row {idx} ({pid})")

        probs: dict[str, float] = {}
        for col in prob_cols:
            try:
                val = float(row[col])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Non-numeric probability {col}={row[col]!r} for {pid}") from exc
            if not math.isfinite(val) or not (0.0 <= val <= 1.0):
                raise ValueError(f"Probability {col}={val} outside [0, 1] for {pid}")
            probs[col[2:]] = val

        prob_sum = sum(probs.values())
        if abs(prob_sum - 1.0) > 1e-6:
            raise ValueError(
                f"Probabilities for {pid} sum to {prob_sum:.10f}, outside 1.0 ± 1e-6"
            )

        max_p = max(probs.values())
        pred_fam = (row.get("predicted_family") or "").strip()
        if pred_fam not in probs:
            raise ValueError(
                f"predicted_family={pred_fam!r} for {pid} not in probability columns {sorted(probs)}"
            )
        if abs(probs[pred_fam] - max_p) > 1e-12:
            best_fam = max(probs.items(), key=lambda kv: kv[1])[0]
            raise ValueError(
                f"predicted_family={pred_fam!r} (p={probs[pred_fam]}) != argmax {best_fam!r} (p={max_p}) for {pid}"
            )

        try:
            conf = float(row["confidence"])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Non-numeric confidence={row['confidence']!r} for {pid}") from exc
        if not math.isfinite(conf) or abs(conf - max_p) > 1e-6:
            raise ValueError(
                f"confidence={conf} != max(p_*)={max_p} for {pid}"
            )

    return {
        "valid": True,
        "classification_dir": str(cdir),
        "scored_count": len(rows),
        "probability_columns": prob_cols,
        "checked_feature_count": len(checked_feature_names),
        "checked_feature_sources": checked_feature_sources,
        "forbidden_columns_found": [],
        "provenance": prov,
        "recomputed_cv_metrics": recomputed_cv,
        "scored_predictions_sha256": sha256_file(scored_pred_path),
    }


# ---------------------------------------------------------------------------
# 5. Benchmark integrity audit
# ---------------------------------------------------------------------------


def _load_records_file(path: Path) -> list[dict[str, Any]]:
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return []
    if path.suffix == ".jsonl":
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    data = json.loads(text)
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        if "pairs" in data and isinstance(data["pairs"], list):
            return data["pairs"]
        if "records" in data and isinstance(data["records"], list):
            return data["records"]
        # Dict keyed by pair_id
        out = []
        for k, v in data.items():
            if isinstance(v, dict):
                rec = dict(v)
                rec.setdefault("pair_id", k)
                out.append(rec)
        return out
    raise ValueError(f"Unsupported record container in {path}")


def _contains_leakage_keys(obj: Any) -> list[str]:
    found: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in WITNESS_LEAKAGE_KEYS:
                found.append(str(k))
            found.extend(_contains_leakage_keys(v))
    elif isinstance(obj, list):
        for item in obj:
            found.extend(_contains_leakage_keys(item))
    return found


def _pair_key(rec: dict[str, Any]) -> str:
    for k in ("pair_id", "id", "puzzle_id"):
        if k in rec and rec[k] is not None:
            return str(rec[k])
    raise ValueError(f"Benchmark record missing pair_id/id/puzzle_id: {rec!r}")


def _puzzle_from_record(rec: dict[str, Any], lookup: dict[str, Puzzle]) -> Puzzle:
    if "puzzle" in rec and isinstance(rec["puzzle"], dict):
        return Puzzle.from_dict(rec["puzzle"])
    if all(k in rec for k in ("starting_values", "targets", "value_limit")):
        return Puzzle.from_dict(rec)
    pid = str(rec.get("puzzle_id") or rec.get("id") or "")
    if pid in lookup:
        return lookup[pid]
    raise ValueError(f"Cannot resolve Puzzle for benchmark record {_pair_key(rec)}")


def audit_benchmark_integrity(benchmark_manifest_path: str | Path) -> dict[str, Any]:
    """Audit G11 global-improvement benchmark manifest, splits, pairs, G10 control, and leakage.

    Verifies:
      1. Disjoint `dev`, `calibration`, and `holdout` splits (no overlap, no duplicates).
      2. Witness programs are stored separately from synthesizer inputs (zero leakage).
      3. Every benchmark pair has valid `incumbent_longer` and `witness_shorter` programs
         via independent 48-register replay, with `len(witness_shorter) < len(incumbent_longer)`.
      4. G10 control was actually executed for every pair and did not recover the improvement.
    """
    mpath = _resolve_path(benchmark_manifest_path)
    if not mpath.is_file():
        raise ValueError(f"Benchmark manifest not found: {mpath}")
    base_dir = mpath.parent
    manifest = json.loads(mpath.read_text(encoding="utf-8"))

    # 1. Verify disjoint splits: dev, calibration, holdout.
    splits_raw = manifest.get("splits")
    if not isinstance(splits_raw, dict):
        raise ValueError("Benchmark manifest missing 'splits' dict")
    required_splits = ("dev", "calibration", "holdout")
    split_sets: dict[str, set[str]] = {}
    for sname in required_splits:
        if sname not in splits_raw or not isinstance(splits_raw[sname], list):
            raise ValueError(f"Benchmark manifest missing split list '{sname}'")
        items = [str(x) for x in splits_raw[sname]]
        if len(items) != len(set(items)):
            raise ValueError(f"Duplicate IDs within benchmark split '{sname}'")
        split_sets[sname] = set(items)

    for i, s1 in enumerate(required_splits):
        for s2 in required_splits[i + 1 :]:
            overlap = sorted(split_sets[s1] & split_sets[s2])
            if overlap:
                raise ValueError(
                    f"Benchmark splits '{s1}' and '{s2}' are not disjoint: overlap={overlap[:10]}"
                )
    all_split_ids = split_sets["dev"] | split_sets["calibration"] | split_sets["holdout"]
    if not all_split_ids:
        raise ValueError("Benchmark splits contain zero pairs")

    # 2. Verify witness programs are stored separately from synthesizer inputs (no leakage).
    inputs_rel = (
        manifest.get("synthesizer_inputs_path")
        or manifest.get("inputs_path")
        or manifest.get("public_inputs_path")
    )
    witnesses_rel = (
        manifest.get("witnesses_path")
        or manifest.get("witness_path")
        or manifest.get("private_witnesses_path")
    )
    if not inputs_rel or not witnesses_rel:
        raise ValueError(
            "Benchmark manifest must specify separate 'synthesizer_inputs_path' and 'witnesses_path'"
        )
    inputs_path = _resolve_path(inputs_rel, base_dir=base_dir)
    witnesses_path = _resolve_path(witnesses_rel, base_dir=base_dir)
    if not inputs_path.is_file():
        raise ValueError(f"Synthesizer inputs file not found: {inputs_path}")
    if not witnesses_path.is_file():
        raise ValueError(f"Witnesses file not found: {witnesses_path}")
    if inputs_path.resolve() == witnesses_path.resolve():
        raise ValueError("Witness leakage: synthesizer_inputs_path and witnesses_path are identical")

    input_records = _load_records_file(inputs_path)
    leak_keys = _contains_leakage_keys(input_records)
    if leak_keys:
        raise ValueError(
            f"Witness leakage detected in synthesizer inputs ({inputs_path.name}): keys={sorted(set(leak_keys))}"
        )

    witness_records = _load_records_file(witnesses_path)
    inputs_by_id = {_pair_key(r): r for r in input_records}
    witnesses_by_id = {_pair_key(r): r for r in witness_records}

    if set(inputs_by_id.keys()) != all_split_ids:
        raise ValueError(
            f"Synthesizer input IDs do not match split IDs: "
            f"missing={sorted(all_split_ids - set(inputs_by_id))[:5]}, "
            f"extra={sorted(set(inputs_by_id) - all_split_ids)[:5]}"
        )
    if set(witnesses_by_id.keys()) != all_split_ids:
        raise ValueError(
            f"Witness IDs do not match split IDs: "
            f"missing={sorted(all_split_ids - set(witnesses_by_id))[:5]}, "
            f"extra={sorted(set(witnesses_by_id) - all_split_ids)[:5]}"
        )

    # Optional puzzle lookup table if puzzles_csv is referenced.
    puzzle_lookup: dict[str, Puzzle] = {}
    puzzles_csv_rel = manifest.get("puzzles_csv")
    if puzzles_csv_rel:
        pcsv = _resolve_path(puzzles_csv_rel, base_dir=base_dir)
        if not pcsv.is_file():
            raise ValueError(f"Referenced puzzles_csv not found: {pcsv}")
        _, puzzle_lookup = _load_puzzles_csv(pcsv)

    # 3. Load G10 control records.
    g10_by_id: dict[str, dict[str, Any]] = {}
    if "g10_control_path" in manifest and manifest["g10_control_path"]:
        g10_path = _resolve_path(manifest["g10_control_path"], base_dir=base_dir)
        if not g10_path.is_file():
            raise ValueError(f"G10 control file not found: {g10_path}")
        for rec in _load_records_file(g10_path):
            g10_by_id[_pair_key(rec)] = rec
    elif isinstance(manifest.get("g10_control"), dict):
        for k, v in manifest["g10_control"].items():
            if isinstance(v, dict):
                g10_by_id[str(k)] = v
    elif isinstance(manifest.get("g10_control"), list):
        for rec in manifest["g10_control"]:
            g10_by_id[_pair_key(rec)] = rec
    else:
        raise ValueError("Benchmark manifest missing 'g10_control_path' or 'g10_control'")

    # 4. Validate every pair via independent replay + check G10 control.
    total_incumbent_steps = 0
    total_witness_steps = 0
    pair_summaries: list[dict[str, Any]] = []

    for pid in sorted(all_split_ids):
        in_rec = inputs_by_id[pid]
        wit_rec = witnesses_by_id[pid]
        puzzle = _puzzle_from_record(in_rec, puzzle_lookup)

        incumbent = in_rec.get("incumbent_longer")
        if incumbent is None:
            raise ValueError(f"Pair {pid} missing 'incumbent_longer' in synthesizer inputs")
        witness = wit_rec.get("witness_shorter")
        if witness is None:
            raise ValueError(f"Pair {pid} missing 'witness_shorter' in witnesses file")

        inc_audit = validate_program_independent(puzzle, incumbent)
        wit_audit = validate_program_independent(puzzle, witness)

        inc_len = inc_audit["steps"]
        wit_len = wit_audit["steps"]
        if not (wit_len < inc_len):
            raise ValueError(
                f"Pair {pid} does not satisfy len(witness_shorter) < len(incumbent_longer): "
                f"{wit_len} vs {inc_len}"
            )

        # Verify G10 control execution & non-recovery.
        if pid not in g10_by_id:
            raise ValueError(f"Missing G10 control record for benchmark pair {pid}")
        g10 = g10_by_id[pid]
        if g10.get("executed") is not True:
            raise ValueError(f"G10 control was not executed for pair {pid}: {g10!r}")
        cpu_s = g10.get("cpu_seconds", 0.0)
        contracts_run = g10.get("contracts_tested", g10.get("contracts_evaluated", 0))
        if not ((isinstance(cpu_s, (int, float)) and cpu_s > 0) or (isinstance(contracts_run, int) and contracts_run > 0)):
            raise ValueError(
                f"G10 control for pair {pid} lacks execution evidence (cpu_seconds={cpu_s!r}, contracts={contracts_run!r})"
            )
        if g10.get("recovered_improvement") is True:
            raise ValueError(f"G10 control recovered the improvement on pair {pid}")
        g10_best = g10.get("g10_best_steps", g10.get("best_steps"))
        if type(g10_best) is not int:
            raise ValueError(f"G10 control for pair {pid} missing integer g10_best_steps/best_steps")
        if g10_best < inc_len:
            raise ValueError(
                f"G10 control improved pair {pid} ({g10_best} < incumbent {inc_len}), "
                f"violating G10-unrecoverable benchmark requirement"
            )

        total_incumbent_steps += inc_len
        total_witness_steps += wit_len
        pair_summaries.append(
            {
                "pair_id": pid,
                "puzzle_id": puzzle.id,
                "incumbent_steps": inc_len,
                "witness_steps": wit_len,
                "witness_saving": inc_len - wit_len,
                "g10_best_steps": g10_best,
            }
        )

    return {
        "valid": True,
        "manifest_path": str(mpath),
        "split_counts": {k: len(v) for k, v in split_sets.items()},
        "splits_disjoint": True,
        "witness_leakage_free": True,
        "g10_control_verified": True,
        "pair_count": len(pair_summaries),
        "total_incumbent_steps": total_incumbent_steps,
        "total_witness_steps": total_witness_steps,
        "total_witness_savings": total_incumbent_steps - total_witness_steps,
        "inputs_sha256": sha256_file(inputs_path),
        "witnesses_sha256": sha256_file(witnesses_path),
    }


# ---------------------------------------------------------------------------
# 6. Portfolio consolidation & external verification
# ---------------------------------------------------------------------------


def _load_puzzles_csv(path: Path) -> tuple[list[str], dict[str, Puzzle]]:
    order: list[str] = []
    puzzles: dict[str, Puzzle] = {}
    with path.open(newline="", encoding="utf-8") as fp:
        for row in csv.DictReader(fp):
            p = Puzzle.from_dict(row)
            if p.id in puzzles:
                raise ValueError(f"Duplicate puzzle ID in {path}: {p.id}")
            order.append(p.id)
            puzzles[p.id] = p
    return order, puzzles


def _load_portfolio_csv(path: Path) -> dict[str, list[list[Any]]]:
    programs: dict[str, list[list[Any]]] = {}
    with path.open(newline="", encoding="utf-8") as fp:
        reader = csv.DictReader(fp)
        if reader.fieldnames != ["id", "program"]:
            raise ValueError(f"Unexpected header in {path}: {reader.fieldnames}")
        for row in reader:
            pid = row["id"]
            if pid in programs:
                raise ValueError(f"Duplicate portfolio ID in {path}: {pid}")
            programs[pid] = json.loads(row["program"])
    return programs


def _write_portfolio_csv(
    path: Path,
    order: list[str],
    programs: dict[str, list[list[Any]]],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fp:
        writer = csv.writer(fp)
        writer.writerow(["id", "program"])
        for pid in order:
            encoded = json.dumps(programs[pid], separators=(",", ":"), ensure_ascii=False)
            writer.writerow([pid, encoded])


def consolidate_and_verify_portfolios(
    baseline_practice_csv: str | Path,
    baseline_scored_csv: str | Path,
    improved_practice: dict[str, Any] | None,
    improved_scored: dict[str, Any] | None,
    out_dir: str | Path,
    practice_puzzles_csv: str | Path,
    scored_puzzles_csv: str | Path,
    *,
    sources_csv: str | Path = "reports/public_frontier_128182/sources.csv",
) -> dict[str, Any]:
    """Consolidate improved candidates onto frozen baselines and verify externally.

    Guarantees:
      - Never overwrites baseline CSVs (checked by path identity and pre/post SHA-256).
      - Enforces 0 overlap with the 36 tkm2261 IDs.
      - Enforces strict non-regression per puzzle (new_len <= old_len; only accepts
        valid candidates with cand_len < base_len, keeping baseline otherwise).
      - Runs external `python3 validate_submission.py <csv> --puzzles <puzzles_csv>`
        subprocess on both consolidated portfolios.
      - Records stdout, return code, SHA-256 hashes, and totals in `verification.json`.
    """
    base_practice_path = _resolve_path(baseline_practice_csv)
    base_scored_path = _resolve_path(baseline_scored_csv)
    prac_puzzles_path = _resolve_path(practice_puzzles_csv)
    scor_puzzles_path = _resolve_path(scored_puzzles_csv)
    out_path = Path(out_dir).resolve()
    out_path.mkdir(parents=True, exist_ok=True)

    for label, p in (
        ("baseline_practice_csv", base_practice_path),
        ("baseline_scored_csv", base_scored_path),
        ("practice_puzzles_csv", prac_puzzles_path),
        ("scored_puzzles_csv", scor_puzzles_path),
    ):
        if not p.is_file():
            raise ValueError(f"{label} not found: {p}")

    out_practice_csv = (out_path / "practice.csv").resolve()
    out_scored_csv = (out_path / "scored.csv").resolve()
    protected = {
        base_practice_path.resolve(),
        base_scored_path.resolve(),
        prac_puzzles_path.resolve(),
        scor_puzzles_path.resolve(),
    }
    if out_practice_csv in protected or out_scored_csv in protected:
        raise ValueError("Refusing to overwrite a baseline or puzzle input CSV")

    baseline_sha_before = {
        "practice": sha256_file(base_practice_path),
        "scored": sha256_file(base_scored_path),
    }

    sources_path, excluded_ids = _load_tkm2261_ids(sources_csv)
    validator_script = ROOT / "validate_submission.py"
    if not validator_script.is_file():
        raise ValueError(f"validate_submission.py not found at {validator_script}")

    datasets = (
        ("practice", prac_puzzles_path, base_practice_path, improved_practice or {}, out_practice_csv),
        ("scored", scor_puzzles_path, base_scored_path, improved_scored or {}, out_scored_csv),
    )

    dataset_reports: dict[str, Any] = {}
    for ds_name, puzzles_path, base_path, candidates, out_csv in datasets:
        order, puzzles = _load_puzzles_csv(puzzles_path)
        audit_provenance(order, sources_csv=sources_path)
        base_programs = _load_portfolio_csv(base_path)
        if set(order) != set(base_programs.keys()):
            raise ValueError(f"Baseline portfolio ID coverage mismatch for {ds_name}")

        baseline_total = sum(len(base_programs[pid]) for pid in order)
        final_programs = {pid: base_programs[pid] for pid in order}
        accepted: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []

        for pid, cand in candidates.items():
            if pid in excluded_ids:
                rejected.append({"id": pid, "reason": "excluded_tkm2261_id"})
                continue
            if pid not in puzzles:
                rejected.append({"id": pid, "reason": "unknown_puzzle_id"})
                continue
            try:
                audit = validate_program_independent(puzzles[pid], cand)
            except Exception as exc:
                rejected.append({"id": pid, "reason": f"invalid_program: {exc}"})
                continue

            cand_list = json.loads(cand) if isinstance(cand, str) else cand
            base_len = len(base_programs[pid])
            cand_len = len(cand_list)
            if cand_len > base_len:
                rejected.append(
                    {
                        "id": pid,
                        "reason": "regression",
                        "baseline_steps": base_len,
                        "candidate_steps": cand_len,
                    }
                )
                continue
            if cand_len == base_len:
                rejected.append(
                    {
                        "id": pid,
                        "reason": "no_improvement",
                        "baseline_steps": base_len,
                        "candidate_steps": cand_len,
                    }
                )
                continue

            final_programs[pid] = cand_list
            accepted.append(
                {
                    "id": pid,
                    "baseline_steps": base_len,
                    "candidate_steps": cand_len,
                    "saved": base_len - cand_len,
                    "sha256": audit["sha256"],
                }
            )

        # Enforce strict non-regression per puzzle (new_len <= old_len).
        for pid in order:
            if len(final_programs[pid]) > len(base_programs[pid]):
                raise RuntimeError(
                    f"Non-regression invariant violated for {pid}: "
                    f"{len(final_programs[pid])} > {len(base_programs[pid])}"
                )

        _write_portfolio_csv(out_csv, order, final_programs)

        cmd = [
            sys.executable,
            str(validator_script),
            str(out_csv),
            "--puzzles",
            str(puzzles_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(
                f"External validate_submission.py failed for {ds_name}: "
                f"rc={proc.returncode}, stdout={proc.stdout!r}, stderr={proc.stderr!r}"
            )

        final_total = sum(len(final_programs[pid]) for pid in order)
        expected_stdout = f"{len(order)} programas válidos, {final_total} instrucciones"
        if proc.stdout.strip() != expected_stdout:
            raise RuntimeError(
                f"External validator stdout mismatch for {ds_name}: "
                f"expected {expected_stdout!r}, got {proc.stdout.strip()!r}"
            )

        dataset_reports[ds_name] = {
            "puzzles_path": str(puzzles_path),
            "puzzles_sha256": sha256_file(puzzles_path),
            "baseline_path": str(base_path),
            "baseline_sha256": baseline_sha_before[ds_name],
            "output_csv": str(out_csv),
            "output_sha256": sha256_file(out_csv),
            "puzzle_count": len(order),
            "baseline_total": baseline_total,
            "final_total": final_total,
            "net_saved": baseline_total - final_total,
            "accepted_count": len(accepted),
            "rejected_count": len(rejected),
            "accepted": accepted,
            "rejected": rejected,
            "external_validator_command": cmd,
            "external_validator_returncode": proc.returncode,
            "external_validator_stdout": proc.stdout.strip(),
        }

    baseline_sha_after = {
        "practice": sha256_file(base_practice_path),
        "scored": sha256_file(base_scored_path),
    }
    if baseline_sha_before != baseline_sha_after:
        raise RuntimeError("Baseline CSV SHA-256 changed during consolidation")

    verification = {
        "baselines_immutable": True,
        "baseline_sha256": baseline_sha_after,
        "excluded_source": EXCLUDED_SOURCE,
        "excluded_count": len(excluded_ids),
        "sources_sha256": sha256_file(sources_path),
        "datasets": dataset_reports,
    }
    verification_path = out_path / "verification.json"
    verification_path.write_text(
        json.dumps(verification, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return verification

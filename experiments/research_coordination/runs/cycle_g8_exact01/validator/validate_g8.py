"""Independent Validator, Epistemological Auditor, and Certificate Archiver for Santa 2026 G8.

Scoped to cycle_g8_exact01/validator/. Does not modify baselines or official files.
Standard library only (plus cross-check import of elf_calculator.constructors.elf_baselines).
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

# Ensure repository root is importable for cross-check with official validate().
_REPO_ROOT = Path(__file__).resolve().parents[5]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from elf_calculator.constructors.elf_baselines import (  # noqa: E402
    MAX_BYTES,
    MAX_STEPS,
    Puzzle,
    validate as official_validate,
)

REQUIRED_G8_METRICS: tuple[str, ...] = (
    "puzzle_id",
    "method",
    "model_type",
    "is_globally_complete",
    "incumbent_length",
    "target_length",
    "status",
    "best_found_length",
    "lower_bound",
    "gap",
    "variables",
    "constraints",
    "states_explored",
    "cpu_seconds",
    "wall_seconds",
    "peak_rss",
    "candidate_hash",
    "validation_status",
)

ALLOWED_G8_STATUSES: frozenset[str] = frozenset(
    {
        "SAT",
        "UNSAT",
        "INFEASIBLE",
        "OPTIMAL",
        "TIME_LIMIT",
        "UNKNOWN",
        "FEASIBLE_NOT_PROVEN",
        "ERROR",
    }
)

RESTRICTED_MODEL_TYPES: frozenset[str] = frozenset(
    {
        "finite_producer_bank_milp",
        "restricted_milp",
        "restricted_exact",
        "heuristic",
        "lns",
        "window_restricted",
        "bounded_pool_milp",
    }
)

_RESTRICTED_MODEL_TOKENS: tuple[str, ...] = (
    "finite_producer_bank",
    "finite_bank",
    "producer_bank",
    "restricted",
    "bounded_pool",
    "heuristic",
    "partial",
    "window",
    "lns",
)

NUM_REGISTERS = 48
ALLOWED_OPS = frozenset({"+", "-", "*", "/"})


def sha256_file(path: Path) -> str:
    """Compute SHA-256 hex digest of a file."""
    h = hashlib.sha256()
    with path.open("rb") as fp:
        for chunk in iter(lambda: fp.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    """Compute SHA-256 hex digest of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def _is_restricted_model_type(model_type: str) -> bool:
    normalized = model_type.strip().lower()
    if normalized in RESTRICTED_MODEL_TYPES:
        return True
    return any(tok in normalized for tok in _RESTRICTED_MODEL_TOKENS)


def _is_nonneg_number(value: Any) -> bool:
    return type(value) in (int, float) and value >= 0


def validate_metrics_row(row: dict[str, Any]) -> dict[str, Any]:
    """Validate a G8 metrics row against the 18-field schema and epistemological rules.

    Raises ValueError on any schema or epistemological violation.
    """
    if not isinstance(row, dict):
        raise ValueError("Metrics row must be a dict")

    missing = [field for field in REQUIRED_G8_METRICS if field not in row]
    if missing:
        raise ValueError(f"Missing required G8 metrics fields: {missing}")

    puzzle_id = row["puzzle_id"]
    if not isinstance(puzzle_id, str) or not puzzle_id.strip():
        raise ValueError("puzzle_id must be a non-empty string")

    method = row["method"]
    if not isinstance(method, str) or not method.strip():
        raise ValueError("method must be a non-empty string")

    model_type = row["model_type"]
    if not isinstance(model_type, str) or not model_type.strip():
        raise ValueError("model_type must be a non-empty string")

    is_globally_complete = row["is_globally_complete"]
    if type(is_globally_complete) is not bool:
        raise ValueError(
            f"is_globally_complete must be a bool, got {type(is_globally_complete).__name__}"
        )

    status = row["status"]
    if status not in ALLOWED_G8_STATUSES:
        raise ValueError(
            f"Invalid G8 status {status!r}; allowed: {sorted(ALLOWED_G8_STATUSES)}"
        )

    # Epistemological guard: never conflate restricted/finite-bank models with global completeness.
    if is_globally_complete and _is_restricted_model_type(model_type):
        raise ValueError(
            f"Epistemological violation: model_type={model_type!r} is restricted "
            f"(e.g. finite producer bank) and MUST NOT set is_globally_complete=True "
            f"(status={status!r})"
        )

    # Non-negative numeric sanity checks (allow None for optional/N/A fields).
    for field in ("incumbent_length", "target_length", "variables", "constraints", "states_explored"):
        val = row[field]
        if val is not None and (type(val) is not int or val < 0):
            raise ValueError(f"Field {field!r} must be a non-negative int or None, got {val!r}")

    for field in ("cpu_seconds", "wall_seconds", "peak_rss"):
        val = row[field]
        if val is not None and not _is_nonneg_number(val):
            raise ValueError(f"Field {field!r} must be a non-negative number or None, got {val!r}")

    if row["best_found_length"] is not None:
        if type(row["best_found_length"]) is not int or row["best_found_length"] < 0:
            raise ValueError(
                f"best_found_length must be a non-negative int or None, got {row['best_found_length']!r}"
            )

    if row["lower_bound"] is not None:
        if type(row["lower_bound"]) not in (int, float) or row["lower_bound"] < 0:
            raise ValueError(
                f"lower_bound must be a non-negative number or None, got {row['lower_bound']!r}"
            )

    if row["gap"] is not None and type(row["gap"]) not in (int, float):
        raise ValueError(f"gap must be a number or None, got {row['gap']!r}")

    if row["candidate_hash"] is not None and not isinstance(row["candidate_hash"], str):
        raise ValueError("candidate_hash must be a string or None")

    if not isinstance(row["validation_status"], str) or not row["validation_status"].strip():
        raise ValueError("validation_status must be a non-empty string")

    return {
        "valid": True,
        "puzzle_id": puzzle_id,
        "method": method,
        "model_type": model_type,
        "is_globally_complete": is_globally_complete,
        "status": status,
    }


def _coerce_puzzle(puzzle: Puzzle | dict[str, Any]) -> Puzzle:
    if isinstance(puzzle, Puzzle):
        return puzzle
    if isinstance(puzzle, dict):
        return Puzzle.from_dict(puzzle)
    raise ValueError(f"Expected Puzzle or dict, got {type(puzzle).__name__}")


def validate_program_g8(
    puzzle: Puzzle | dict[str, Any],
    program: list[list[Any]] | str,
) -> dict[str, Any]:
    """Independent 48-register Santa 2026 replay + cross-check with official validate().

    Raises ValueError on any semantic, arithmetic, size, or cross-check violation.
    """
    p = _coerce_puzzle(puzzle)

    if type(p.registers) is not int or p.registers != NUM_REGISTERS:
        raise ValueError(f"Expected exactly {NUM_REGISTERS} registers, got {p.registers!r}")
    if not (1 <= len(p.starting_values) <= NUM_REGISTERS):
        raise ValueError(f"Invalid starting_values length: {len(p.starting_values)}")
    if type(p.value_limit) is not int or p.value_limit < 1:
        raise ValueError(f"Invalid value_limit: {p.value_limit!r}")
    if not p.targets:
        raise ValueError("Puzzle has empty targets")
    for v in list(p.starting_values) + list(p.targets):
        if type(v) is not int or not (1 <= v <= p.value_limit):
            raise ValueError(f"Initial/target value out of [1, {p.value_limit}]: {v!r}")

    if isinstance(program, str):
        raw_bytes = program.encode("utf-8")
        if len(raw_bytes) > MAX_BYTES:
            raise ValueError(f"Raw program JSON exceeds {MAX_BYTES} UTF-8 bytes ({len(raw_bytes)})")
        try:
            parsed_program = json.loads(program)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Malformed program JSON: {exc}") from exc
    else:
        parsed_program = program

    if not isinstance(parsed_program, list):
        raise ValueError(f"Program must be a list of instructions, got {type(parsed_program).__name__}")
    if len(parsed_program) > MAX_STEPS:
        raise ValueError(f"Program exceeds {MAX_STEPS} instructions ({len(parsed_program)})")

    encoded = json.dumps(parsed_program, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(encoded) > MAX_BYTES:
        raise ValueError(f"Encoded program exceeds {MAX_BYTES} UTF-8 bytes ({len(encoded)})")

    # Independent 48-register replay.
    registers: list[int | None] = [None] * NUM_REGISTERS
    for idx, val in enumerate(p.starting_values):
        registers[idx] = val

    target_set = set(p.targets)
    covered: set[int] = set(p.starting_values) & target_set

    for step, instr in enumerate(parsed_program, start=1):
        if not isinstance(instr, list) or len(instr) != 4:
            raise ValueError(f"Step {step}: instruction must be a 4-element list, got {instr!r}")
        op, i, j, d = instr
        if op not in ALLOWED_OPS:
            raise ValueError(f"Step {step}: illegal operator {op!r}")
        for name, reg_idx in (("i", i), ("j", j), ("d", d)):
            if type(reg_idx) is not int or not (0 <= reg_idx < NUM_REGISTERS):
                raise ValueError(
                    f"Step {step}: register {name}={reg_idx!r} out of range 0..{NUM_REGISTERS - 1}"
                )

        a = registers[i]
        b = registers[j]
        if a is None or b is None:
            raise ValueError(f"Step {step}: uninitialized operand register (i={i}->{a}, j={j}->{b})")

        if op == "+":
            result = a + b
        elif op == "-":
            if a <= b:
                raise ValueError(f"Step {step}: non-positive subtraction ({a} - {b} = {a - b})")
            result = a - b
        elif op == "*":
            result = a * b
        else:  # op == "/"
            if b == 0 or a % b != 0:
                raise ValueError(f"Step {step}: non-exact division ({a} / {b})")
            result = a // b

        if not (1 <= result <= p.value_limit):
            raise ValueError(
                f"Step {step}: intermediate value {result} outside [1, {p.value_limit}]"
            )

        registers[d] = result
        if result in target_set:
            covered.add(result)

    missing_targets = sorted(target_set - covered)
    if missing_targets:
        raise ValueError(f"Uncovered targets ({len(missing_targets)}): {missing_targets[:10]}")

    # Mandatory cross-check against official elf_baselines.validate().
    try:
        official_res = official_validate(p, parsed_program)
    except Exception as exc:
        raise ValueError(f"Official validate() cross-check disagreed: {exc}") from exc

    if not official_res.get("valid") or official_res.get("steps") != len(parsed_program):
        raise ValueError(
            f"Official validate() mismatch: expected steps={len(parsed_program)}, got {official_res}"
        )

    return {
        "id": p.id,
        "valid": True,
        "steps": len(parsed_program),
        "bytes": len(encoded),
        "covered": len(covered),
        "total_targets": len(target_set),
        "program_sha256": sha256_bytes(encoded),
        "official_cross_check": True,
    }


def _safe_filename_token(token: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", token.strip())
    if not cleaned:
        raise ValueError(f"Cannot derive safe filename token from {token!r}")
    return cleaned


def record_certificate(
    cert_dir: Path | str,
    record: dict[str, Any],
    puzzle: Puzzle | dict[str, Any],
) -> dict[str, Any]:
    """Audit and archive a structured JSON certificate for an UNSAT or INFEASIBLE result."""
    validate_metrics_row(record)
    p = _coerce_puzzle(puzzle)

    if record["status"] not in ("UNSAT", "INFEASIBLE"):
        raise ValueError(
            f"Certificates can only be recorded for UNSAT/INFEASIBLE results, got {record['status']!r}"
        )
    if record["puzzle_id"] != p.id:
        raise ValueError(
            f"Record puzzle_id ({record['puzzle_id']!r}) does not match puzzle.id ({p.id!r})"
        )

    is_globally_complete = record["is_globally_complete"]
    raw_restrictions = record.get("restrictions")

    if is_globally_complete:
        if raw_restrictions not in (None, {}, [], ""):
            raise ValueError(
                "Globally complete certificate cannot declare non-empty restrictions; "
                "set is_globally_complete=False if the model is restricted."
            )
        restrictions: Any = None
        optimality_scope = "global_santa_2026_exact"
    else:
        if raw_restrictions is not None:
            restrictions = raw_restrictions
        else:
            restrictions = {
                "model_type": record["model_type"],
                "pool_hash": record.get("pool_hash"),
                "rule_count": record.get("rule_count"),
                "note": "Restricted model; UNSAT/INFEASIBLE applies ONLY within this restricted pool/model.",
            }
        optimality_scope = "restricted_model_only"

    cross_checked_by = record.get("cross_checked_by")
    if cross_checked_by:
        verification_note = (
            f"Independently cross-checked by second exact method: {cross_checked_by}. "
            "Caveat: a raw solver UNSAT/INFEASIBLE log alone is not a formal machine-checked proof."
        )
    else:
        verification_note = (
            "NOT independently cross-checked by a second exact method "
            "(e.g., A1 direct MILP vs A2 C++ B&B). "
            "Caveat: a raw solver UNSAT/INFEASIBLE log alone is not a formal machine-checked proof."
        )

    cert_payload: dict[str, Any] = {
        "schema_version": "g8_certificate_v1",
        "recorded_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "puzzle_id": p.id,
        "starting_values": list(p.starting_values),
        "targets": list(p.targets),
        "value_limit": p.value_limit,
        "target_length": record["target_length"],
        "incumbent_length": record["incumbent_length"],
        "method": record["method"],
        "model_type": record["model_type"],
        "is_globally_complete": is_globally_complete,
        "optimality_scope": optimality_scope,
        "restrictions": restrictions,
        "solver_status": record["status"],
        "solver_message": str(record.get("solver_message", "")),
        "variables": record["variables"],
        "constraints": record["constraints"],
        "states_explored": record["states_explored"],
        "cpu_seconds": record["cpu_seconds"],
        "wall_seconds": record["wall_seconds"],
        "independent_verification_note": verification_note,
    }

    out_dir = Path(cert_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{_safe_filename_token(p.id)}_{_safe_filename_token(record['method'])}.json"
    cert_path = out_dir / filename

    serialized = json.dumps(cert_payload, indent=2, sort_keys=False) + "\n"
    cert_path.write_text(serialized, encoding="utf-8")

    return {
        "path": str(cert_path),
        "sha256": sha256_file(cert_path),
        "certificate": cert_payload,
    }


def _resolve_repo_root(manifest_path: Path, repo_root: Path | None = None) -> Path:
    if repo_root is not None:
        return Path(repo_root).resolve()
    resolved = manifest_path.resolve()
    for parent in resolved.parents:
        if (parent / "validate_submission.py").exists() and (parent / "practice_puzzles.csv").exists():
            return parent
    return _REPO_ROOT


def _resolve_path(base_root: Path, rel_or_abs: str) -> Path:
    p = Path(rel_or_abs)
    return p if p.is_absolute() else (base_root / p)


def _load_excluded_ids(sources_csv: Path, excluded_source: str) -> set[str]:
    if not sources_csv.exists():
        raise ValueError(f"Sources CSV not found: {sources_csv}")
    excluded: set[str] = set()
    with sources_csv.open(newline="", encoding="utf-8") as fp:
        for row in csv.DictReader(fp):
            if excluded_source in (row.get("source") or ""):
                excluded.add(row["id"])
    return excluded


def verify_g8_provenance(
    manifest_path: Path | str,
    candidate_ids: list[str] | set[str] | None = None,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    """Verify SHA-256 of all frozen files in manifest.json and ensure 0 excluded tkm2261 IDs."""
    mpath = Path(manifest_path).resolve()
    if not mpath.exists():
        raise ValueError(f"Manifest not found: {mpath}")

    manifest = json.loads(mpath.read_text(encoding="utf-8"))
    root = _resolve_repo_root(mpath, repo_root)

    baselines = manifest.get("baselines", {})
    sha_map = baselines.get("sha256", {})
    if not sha_map:
        raise ValueError("Manifest baselines.sha256 is missing or empty")

    verified_files: dict[str, str] = {}
    for rel_path, expected_sha in sha_map.items():
        target_path = _resolve_path(root, rel_path)
        if not target_path.exists():
            raise ValueError(f"Frozen baseline file missing: {target_path}")
        actual_sha = sha256_file(target_path)
        if actual_sha != expected_sha:
            raise ValueError(
                f"SHA-256 mismatch for frozen file {rel_path}: "
                f"expected {expected_sha}, got {actual_sha}"
            )
        verified_files[rel_path] = actual_sha

    excluded_source = baselines.get("excluded_source", "tkm2261")
    sources_csv = _resolve_path(root, baselines["sources_csv"])
    excluded_ids = _load_excluded_ids(sources_csv, excluded_source)
    expected_excluded_count = baselines.get("excluded_count")
    if expected_excluded_count is not None and len(excluded_ids) != expected_excluded_count:
        raise ValueError(
            f"Excluded ID count mismatch for {excluded_source!r}: "
            f"expected {expected_excluded_count}, found {len(excluded_ids)}"
        )

    violations: list[str] = []

    # Check all cohorts in manifest.
    cohorts = manifest.get("cohorts", {})
    cohorts_checked: dict[str, int] = {}
    for cohort_name, ids in cohorts.items():
        id_set = set(ids)
        cohorts_checked[cohort_name] = len(id_set)
        overlap = sorted(id_set & excluded_ids)
        if overlap:
            violations.append(f"cohort:{cohort_name}={overlap}")

    # Check scored_puzzles and scored_portfolio CSVs.
    for key in ("scored_puzzles", "scored_portfolio"):
        if key in baselines:
            csv_path = _resolve_path(root, baselines[key])
            with csv_path.open(newline="", encoding="utf-8") as fp:
                csv_ids = {row["id"] for row in csv.DictReader(fp)}
            overlap = sorted(csv_ids & excluded_ids)
            if overlap:
                violations.append(f"{key}={overlap}")

    # Check optional candidate IDs.
    if candidate_ids is not None:
        overlap = sorted(set(candidate_ids) & excluded_ids)
        if overlap:
            violations.append(f"candidates={overlap}")

    if violations:
        raise ValueError(
            f"Provenance violation: excluded {excluded_source!r} IDs detected: {'; '.join(violations)}"
        )

    return {
        "valid": True,
        "manifest_path": str(mpath),
        "verified_files": verified_files,
        "excluded_source": excluded_source,
        "excluded_count": len(excluded_ids),
        "excluded_ids_found": [],
        "cohorts_checked": cohorts_checked,
    }


def _extract_candidate_program(entry: Any) -> list[list[Any]]:
    if isinstance(entry, dict) and "program" in entry:
        prog = entry["program"]
    else:
        prog = entry
    if isinstance(prog, str):
        prog = json.loads(prog)
    return prog


def _load_puzzles_csv(path: Path) -> list[Puzzle]:
    with path.open(newline="", encoding="utf-8") as fp:
        return [Puzzle.from_dict(row) for row in csv.DictReader(fp)]


def _load_portfolio_csv(path: Path) -> dict[str, list[list[Any]]]:
    programs: dict[str, list[list[Any]]] = {}
    with path.open(newline="", encoding="utf-8") as fp:
        for row in csv.DictReader(fp):
            programs[row["id"]] = json.loads(row["program"])
    return programs


def consolidate_g8_portfolios(
    manifest_path: Path | str,
    candidate_programs_by_dataset: dict[str, dict[str, Any]],
    out_dir: Path | str,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    """Consolidate practice (200) and scored (97 eligible) portfolios strictly and verify externally.

    Accepts ONLY strictly shorter programs (len(cand) < len(base)) that pass validate_program_g8
    and belong to authorized IDs. Runs external validate_submission.py on both outputs and writes
    verification.json with SHA-256 digests and baseline immutability confirmation.
    """
    mpath = Path(manifest_path).resolve()
    manifest = json.loads(mpath.read_text(encoding="utf-8"))
    root = _resolve_repo_root(mpath, repo_root)

    all_candidate_ids: set[str] = set()
    for ds_name, ds_cands in (candidate_programs_by_dataset or {}).items():
        if ds_name not in ("practice", "scored"):
            raise ValueError(f"Unsupported dataset key {ds_name!r}; expected 'practice' or 'scored'")
        all_candidate_ids.update(ds_cands.keys())

    # Pre-consolidation provenance & baseline immutability check (rejects any tkm2261 ID).
    provenance_before = verify_g8_provenance(mpath, candidate_ids=all_candidate_ids, repo_root=root)

    out_path = Path(out_dir).resolve()
    out_path.mkdir(parents=True, exist_ok=True)

    baselines = manifest["baselines"]
    dataset_specs = {
        "practice": {
            "puzzles_csv": _resolve_path(root, baselines["practice_puzzles"]),
            "portfolio_csv": _resolve_path(root, baselines["practice_portfolio"]),
            "expected_count": baselines.get("practice_count", 200),
            "out_csv": out_path / "practice.csv",
        },
        "scored": {
            "puzzles_csv": _resolve_path(root, baselines["scored_puzzles"]),
            "portfolio_csv": _resolve_path(root, baselines["scored_portfolio"]),
            "expected_count": baselines.get("scored_eligible_count", 97),
            "out_csv": out_path / "scored.csv",
        },
    }

    validator_script = root / "validate_submission.py"
    if not validator_script.exists():
        raise ValueError(f"External validator not found: {validator_script}")

    dataset_reports: dict[str, Any] = {}

    for ds_name, spec in dataset_specs.items():
        puzzles = _load_puzzles_csv(spec["puzzles_csv"])
        if len(puzzles) != spec["expected_count"]:
            raise ValueError(
                f"Dataset {ds_name}: expected {spec['expected_count']} puzzles, found {len(puzzles)}"
            )
        puzzle_map = {p.id: p for p in puzzles}
        base_programs = _load_portfolio_csv(spec["portfolio_csv"])

        ds_candidates = (candidate_programs_by_dataset or {}).get(ds_name, {})
        accepted: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []

        # Flag any candidate IDs not belonging to this authorized dataset.
        for cid in sorted(ds_candidates.keys()):
            if cid not in puzzle_map:
                rejected.append(
                    {"puzzle_id": cid, "reason": f"unauthorized_id_for_{ds_name}"}
                )

        consolidated_rows: list[dict[str, str]] = []
        baseline_total = 0
        consolidated_total = 0

        for puzzle in puzzles:
            if puzzle.id not in base_programs:
                raise ValueError(f"Baseline portfolio for {ds_name} missing puzzle {puzzle.id}")
            base_prog = base_programs[puzzle.id]
            base_len = len(base_prog)
            baseline_total += base_len

            chosen_prog = base_prog
            if puzzle.id in ds_candidates:
                cand_entry = ds_candidates[puzzle.id]
                try:
                    cand_prog = _extract_candidate_program(cand_entry)
                    val_res = validate_program_g8(puzzle, cand_prog)
                    cand_len = val_res["steps"]
                    if cand_len < base_len:
                        chosen_prog = cand_prog
                        accepted.append(
                            {
                                "puzzle_id": puzzle.id,
                                "baseline_length": base_len,
                                "new_length": cand_len,
                                "delta": cand_len - base_len,
                                "program_sha256": val_res["program_sha256"],
                            }
                        )
                    else:
                        rejected.append(
                            {
                                "puzzle_id": puzzle.id,
                                "baseline_length": base_len,
                                "candidate_length": cand_len,
                                "reason": "not_strictly_shorter",
                            }
                        )
                except Exception as exc:
                    rejected.append(
                        {
                            "puzzle_id": puzzle.id,
                            "baseline_length": base_len,
                            "reason": f"invalid_candidate: {exc}",
                        }
                    )

            consolidated_total += len(chosen_prog)
            consolidated_rows.append(
                {
                    "id": puzzle.id,
                    "program": json.dumps(chosen_prog, separators=(",", ":"), ensure_ascii=False),
                }
            )

        out_csv: Path = spec["out_csv"]
        with out_csv.open("w", newline="", encoding="utf-8") as fp:
            writer = csv.DictWriter(fp, fieldnames=["id", "program"])
            writer.writeheader()
            writer.writerows(consolidated_rows)

        # External validation via validate_submission.py
        cmd = [
            sys.executable,
            str(validator_script),
            str(out_csv),
            "--puzzles",
            str(spec["puzzles_csv"]),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise ValueError(
                f"External validate_submission.py failed for {ds_name} (rc={proc.returncode}): "
                f"{proc.stderr.strip() or proc.stdout.strip()}"
            )

        dataset_reports[ds_name] = {
            "puzzles_count": len(puzzles),
            "baseline_total": baseline_total,
            "consolidated_total": consolidated_total,
            "delta": consolidated_total - baseline_total,
            "accepted_count": len(accepted),
            "rejected_count": len(rejected),
            "accepted_improvements": accepted,
            "rejected_candidates": rejected,
            "csv_path": str(out_csv),
            "csv_sha256": sha256_file(out_csv),
            "external_validator_command": cmd,
            "external_validator_returncode": proc.returncode,
            "external_validator_stdout": proc.stdout.strip(),
        }

    # Post-consolidation baseline immutability check.
    provenance_after = verify_g8_provenance(mpath, repo_root=root)
    immutability_confirmed = (
        provenance_before["verified_files"] == provenance_after["verified_files"]
    )
    if not immutability_confirmed:
        raise ValueError("Baseline immutability check failed after consolidation!")

    verification_report: dict[str, Any] = {
        "schema_version": "g8_verification_v1",
        "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "manifest_path": str(mpath),
        "provenance_verified": True,
        "excluded_source": provenance_after["excluded_source"],
        "excluded_count": provenance_after["excluded_count"],
        "baseline_immutability_confirmed": immutability_confirmed,
        "baseline_sha256_verified": provenance_after["verified_files"],
        "datasets": dataset_reports,
    }

    verification_path = out_path / "verification.json"
    verification_path.write_text(
        json.dumps(verification_report, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )
    verification_report["verification_json_path"] = str(verification_path)
    verification_report["verification_json_sha256"] = sha256_file(verification_path)
    return verification_report

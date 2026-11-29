"""Independent validation, provenance auditing, and portfolio consolidation for Santa 2026 G10.

This module is strictly validation-only (no heuristics, no baseline mutations).
"""
from __future__ import annotations

import csv
import hashlib
import json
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

# All 22 required contract-level metric fields specified in G10 Section 15.
REQUIRED_CONTRACT_METRICS: tuple[str, ...] = (
    "puzzle_id",
    "contract_id",
    "region_size",
    "input_count",
    "output_count",
    "target_count",
    "slack",
    "shared_outputs",
    "private_producers",
    "expansion_depth",
    "method",
    "status",
    "regional_cost_before",
    "regional_cost_after",
    "global_dag_before",
    "global_dag_after",
    "physical_before",
    "physical_after",
    "cpu_seconds",
    "states_explored",
    "candidate_hash",
    "validation_status",
)

NUM_REGISTERS = 48
ALLOWED_OPS = ("+", "-", "*", "/")


def sha256_file(path: Path) -> str:
    """Compute SHA-256 hex digest of a file."""
    h = hashlib.sha256()
    with path.open("rb") as fp:
        for chunk in iter(lambda: fp.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _resolve_repo_root(manifest_path: Path) -> Path:
    """Find repository root containing validate_submission.py and practice_puzzles.csv."""
    for candidate in (ROOT, *manifest_path.resolve().parents):
        if (candidate / "validate_submission.py").is_file() and (candidate / "practice_puzzles.csv").is_file():
            return candidate
    return ROOT


def validate_contract_metrics_row(row: dict[str, Any]) -> None:
    """Verify a contract metrics record contains all REQUIRED_CONTRACT_METRICS."""
    if not isinstance(row, dict):
        raise ValueError("Contract metrics row must be a dict")
    missing = [k for k in REQUIRED_CONTRACT_METRICS if k not in row]
    if missing:
        raise ValueError(f"Missing required G10 contract metric fields: {missing}")


def _extract_ids(obj: Any) -> set[str]:
    """Recursively extract string puzzle IDs from cohort structures."""
    found: set[str] = set()
    if isinstance(obj, str):
        found.add(obj)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str) and (k.startswith("scored_") or k.startswith("practice_")):
                found.add(k)
            found.update(_extract_ids(v))
    elif isinstance(obj, (list, tuple, set, frozenset)):
        for item in obj:
            found.update(_extract_ids(item))
    return found


def verify_g10_provenance(
    manifest_path: str | Path,
    *,
    cohorts: Any = None,
    candidate_ids: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Verify SHA-256 of every frozen file in manifest.json and ensure 0 excluded tkm2261 IDs.

    Checks:
      1. Every file in `baselines.sha256` matches its recorded SHA-256.
      2. Every reused engine in `reused_engines` matches its recorded SHA-256.
      3. `sources.csv` matches `excluded_count` (36) and `scored_historical` (128182).
      4. 0 excluded IDs appear in `scored_puzzles`, `scored_portfolio`, `practice_puzzles`,
         `practice_portfolio`, any supplied `cohorts`, or any supplied `candidate_ids`.
    """
    mpath = Path(manifest_path)
    if not mpath.is_file():
        raise ValueError(f"Manifest not found: {mpath}")
    repo_root = _resolve_repo_root(mpath)
    manifest = json.loads(mpath.read_text(encoding="utf-8"))

    baselines = manifest.get("baselines", {})
    sha_map = baselines.get("sha256", {})
    if not sha_map:
        raise ValueError("Manifest baselines.sha256 is missing or empty")

    verified_files: dict[str, str] = {}
    for rel_path, expected_hash in sha_map.items():
        full_path = repo_root / rel_path
        if not full_path.is_file():
            raise ValueError(f"Frozen baseline file missing: {rel_path}")
        actual_hash = sha256_file(full_path)
        if actual_hash != expected_hash:
            raise ValueError(
                f"SHA-256 mismatch for frozen file {rel_path}: "
                f"expected {expected_hash}, got {actual_hash}"
            )
        verified_files[rel_path] = actual_hash

    reused = manifest.get("reused_engines", {})
    for key, val in reused.items():
        if key.endswith("_sha256"):
            engine_key = key[: -len("_sha256")]
            rel_path = reused.get(engine_key)
            if not rel_path:
                raise ValueError(f"Missing engine path for {key}")
            full_path = repo_root / rel_path
            if not full_path.is_file():
                raise ValueError(f"Reused engine file missing: {rel_path}")
            actual_hash = sha256_file(full_path)
            if actual_hash != val:
                raise ValueError(
                    f"SHA-256 mismatch for reused engine {rel_path}: "
                    f"expected {val}, got {actual_hash}"
                )
            verified_files[rel_path] = actual_hash

    sources_rel = baselines.get("sources_csv")
    excluded_source = baselines.get("excluded_source", "tkm2261")
    expected_excluded_count = int(baselines.get("excluded_count", 36))
    expected_historical = int(baselines.get("scored_historical", 128182))

    sources_path = repo_root / sources_rel
    with sources_path.open(newline="", encoding="utf-8") as fp:
        source_rows = list(csv.DictReader(fp))
    excluded_ids = {r["id"] for r in source_rows if r.get("source") == excluded_source}
    historical_total = sum(int(r["instructions"]) for r in source_rows)
    if len(excluded_ids) != expected_excluded_count:
        raise ValueError(
            f"Excluded ID count mismatch for {excluded_source}: "
            f"expected {expected_excluded_count}, got {len(excluded_ids)}"
        )
    if historical_total != expected_historical:
        raise ValueError(
            f"Historical instruction total mismatch: "
            f"expected {expected_historical}, got {historical_total}"
        )

    def _csv_ids(rel: str) -> list[str]:
        with (repo_root / rel).open(newline="", encoding="utf-8") as fp:
            return [r["id"] for r in csv.DictReader(fp)]

    scored_puzzle_ids = _csv_ids(baselines["scored_puzzles"])
    scored_portfolio_ids = _csv_ids(baselines["scored_portfolio"])
    practice_puzzle_ids = _csv_ids(baselines["practice_puzzles"])
    practice_portfolio_ids = _csv_ids(baselines["practice_portfolio"])

    if len(scored_puzzle_ids) != int(baselines["scored_eligible_count"]):
        raise ValueError(
            f"Scored puzzle count mismatch: expected {baselines['scored_eligible_count']}, "
            f"got {len(scored_puzzle_ids)}"
        )
    if set(scored_puzzle_ids) != set(scored_portfolio_ids):
        raise ValueError("Scored portfolio IDs do not match scored eligible puzzles")
    if len(practice_puzzle_ids) != int(baselines["practice_count"]):
        raise ValueError(
            f"Practice puzzle count mismatch: expected {baselines['practice_count']}, "
            f"got {len(practice_puzzle_ids)}"
        )
    if set(practice_puzzle_ids) != set(practice_portfolio_ids):
        raise ValueError("Practice portfolio IDs do not match practice puzzles")

    for label, id_set in (
        ("scored_puzzles", set(scored_puzzle_ids)),
        ("scored_portfolio", set(scored_portfolio_ids)),
        ("practice_puzzles", set(practice_puzzle_ids)),
        ("practice_portfolio", set(practice_portfolio_ids)),
    ):
        leaked = sorted(id_set & excluded_ids)
        if leaked:
            raise ValueError(f"Excluded {excluded_source} IDs found in {label}: {leaked}")

    if cohorts is not None:
        cohort_ids = _extract_ids(cohorts)
        leaked = sorted(cohort_ids & excluded_ids)
        if leaked:
            raise ValueError(f"Excluded {excluded_source} IDs found in cohorts: {leaked}")

    if candidate_ids is not None:
        leaked = sorted(set(candidate_ids) & excluded_ids)
        if leaked:
            raise ValueError(f"Excluded {excluded_source} IDs found in candidates: {leaked}")

    return {
        "manifest_path": str(mpath.resolve()),
        "run_id": manifest.get("run_id"),
        "verified_files": verified_files,
        "excluded_source": excluded_source,
        "excluded_count": len(excluded_ids),
        "excluded_ids": sorted(excluded_ids),
        "scored_eligible_count": len(scored_puzzle_ids),
        "practice_count": len(practice_puzzle_ids),
        "scored_historical": historical_total,
        "clean": True,
    }


def _check_puzzle_spec(puzzle: Puzzle) -> None:
    if not isinstance(puzzle, Puzzle):
        raise ValueError("Expected Puzzle instance")
    if type(puzzle.registers) is not int or puzzle.registers != NUM_REGISTERS:
        raise ValueError(f"Expected {NUM_REGISTERS} registers, got {puzzle.registers}")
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


def validate_program_g10(puzzle: Puzzle, program: list[list[Any]] | str) -> dict[str, Any]:
    """Independent 48-register replay + cross-check with elf_baselines.validate().

    Enforces:
      - 48 registers (0..47), initialized source operands
      - Exact +, -, *, /; strictly positive subtraction; zero-remainder division
      - 1 <= v <= value_limit for every intermediate
      - Historical coverage of all puzzle targets
      - <= 4096 instructions and <= 131072 UTF-8 bytes
      - Agreement with elf_calculator.constructors.elf_baselines.validate(puzzle, program)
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
                    f"Register {idx_name} out of range 0..{NUM_REGISTERS - 1} at step {step}: {idx_val!r}"
                )
        a = regs[i]
        b = regs[j]
        if a is None or b is None:
            raise ValueError(f"Uninitialized source register at step {step}: i={i} ({a}), j={j} ({b})")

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

    # Cross-check with official baseline validator.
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


def _extract_live_dag(puzzle: Puzzle, program: list[list[Any]]) -> dict[int, tuple[str, int, int]]:
    """Independently replay program and extract the acyclic live value DAG for targets."""
    seeds = set(puzzle.starting_values)
    regs: list[int | None] = list(puzzle.starting_values) + [None] * (
        NUM_REGISTERS - len(puzzle.starting_values)
    )
    recipes: dict[int, tuple[str, int, int]] = {}

    for op, i, j, d in program:
        a = regs[i]
        b = regs[j]
        assert a is not None and b is not None
        if op == "+":
            v = a + b
        elif op == "-":
            v = a - b
        elif op == "*":
            v = a * b
        else:
            v = a // b
        regs[d] = v
        if v not in seeds and v not in recipes:
            recipes[v] = (op, a, b)

    # 3-color DFS from targets to extract live producers and verify acyclicity.
    state: dict[int, int] = {}  # 1 = visiting, 2 = visited
    order: list[int] = []

    def dfs(val: int) -> None:
        if val in seeds:
            return
        st = state.get(val, 0)
        if st == 2:
            return
        if st == 1:
            raise ValueError(f"Cycle detected in incumbent live DAG at value {val}")
        if val not in recipes:
            raise ValueError(f"Missing producer for live value {val}")
        state[val] = 1
        _, a, b = recipes[val]
        dfs(a)
        dfs(b)
        state[val] = 2
        order.append(val)

    for target in puzzle.targets:
        dfs(target)

    return {v: recipes[v] for v in order}


def _as_unique_int_set(raw: Any, field_name: str) -> set[int]:
    if not isinstance(raw, (list, tuple, set, frozenset)):
        raise ValueError(f"Contract field '{field_name}' must be a collection of ints")
    items = list(raw)
    for x in items:
        if type(x) is not int or x < 1:
            raise ValueError(f"Contract field '{field_name}' contains non-positive/non-int value: {x!r}")
    unique = set(items)
    if len(unique) != len(items):
        raise ValueError(f"Contract field '{field_name}' contains duplicate values")
    return unique


def validate_scaffold_contract(
    puzzle: Puzzle,
    incumbent_program: list[list[Any]],
    contract: dict[str, Any],
) -> dict[str, Any]:
    """Independently validate a G10 scaffold contract against an incumbent program.

    Verifies:
      - Incumbent program is valid under validate_program_g10.
      - Region nodes are non-empty subset of live incumbent producers.
      - Exact inputs, outputs, and external_consumers.
      - Convexity (no input has any ancestor inside the region).
      - No cycles in the live DAG, induced subgraph, or contracted graph.
      - slack == region_size - 1 - output_count.
      - target_count == len(set(nodes) & set(puzzle.targets)).
    """
    validate_program_g10(puzzle, incumbent_program)
    if not isinstance(contract, dict):
        raise ValueError("Contract must be a dict")

    for req in ("nodes", "inputs", "outputs", "external_consumers", "slack", "target_count"):
        if req not in contract:
            raise ValueError(f"Contract missing required field '{req}'")

    live_dag = _extract_live_dag(puzzle, incumbent_program)
    seeds = set(puzzle.starting_values)

    nodes = _as_unique_int_set(contract["nodes"], "nodes")
    if not nodes:
        raise ValueError("Contract nodes must be non-empty")
    if not nodes <= live_dag.keys():
        absent = sorted(nodes - live_dag.keys())
        raise ValueError(f"Contract nodes absent from live incumbent DAG: {absent[:10]}")

    survivors = {v: rule for v, rule in live_dag.items() if v not in nodes}

    expected_inputs = {
        operand for v in nodes for operand in live_dag[v][1:] if operand not in nodes
    }
    given_inputs = _as_unique_int_set(contract["inputs"], "inputs")
    if given_inputs != expected_inputs:
        raise ValueError(
            f"Contract inputs mismatch: expected {sorted(expected_inputs)}, got {sorted(given_inputs)}"
        )

    expected_external: set[tuple[int, int]] = {
        (operand, consumer)
        for consumer, (_, a, b) in survivors.items()
        for operand in (a, b)
        if operand in nodes
    }
    raw_ext = contract["external_consumers"]
    if not isinstance(raw_ext, (list, tuple)):
        raise ValueError("Contract field 'external_consumers' must be a list of [output, consumer] pairs")
    given_external: set[tuple[int, int]] = set()
    for pair in raw_ext:
        if (
            not isinstance(pair, (list, tuple))
            or len(pair) != 2
            or type(pair[0]) is not int
            or type(pair[1]) is not int
        ):
            raise ValueError(f"Malformed external_consumers entry: {pair!r}")
        t = (pair[0], pair[1])
        if t in given_external:
            raise ValueError(f"Duplicate external_consumers entry: {t}")
        given_external.add(t)
    if given_external != expected_external:
        raise ValueError(
            f"Contract external_consumers mismatch: expected {sorted(expected_external)}, "
            f"got {sorted(given_external)}"
        )

    expected_outputs = (nodes & set(puzzle.targets)) | {out for out, _ in expected_external}
    given_outputs = _as_unique_int_set(contract["outputs"], "outputs")
    if not expected_outputs or given_outputs != expected_outputs:
        raise ValueError(
            f"Contract outputs mismatch: expected {sorted(expected_outputs)}, got {sorted(given_outputs)}"
        )

    # Convexity check: no input may have any ancestor inside `nodes`.
    ancestors_cache: dict[int, set[int]] = {}

    def get_ancestors(val: int) -> set[int]:
        if val in seeds:
            return set()
        if val in ancestors_cache:
            return ancestors_cache[val]
        _, a, b = live_dag[val]
        anc = {a, b} | get_ancestors(a) | get_ancestors(b)
        ancestors_cache[val] = anc
        return anc

    for inp in expected_inputs:
        overlap = nodes & get_ancestors(inp)
        if overlap:
            raise ValueError(
                f"Non-convex boundary: input {inp} depends on removed region node(s) {sorted(overlap)}"
            )

    # Explicit acyclicity check on the contracted DAG (collapsing `nodes` to a supernode).
    supernode = -1
    adj: dict[int, set[int]] = defaultdict(set)
    indeg: dict[int, int] = defaultdict(int)
    vertices: set[int] = set(survivors.keys()) | seeds | {supernode}
    for v in vertices:
        indeg.setdefault(v, 0)

    for v, (_, a, b) in survivors.items():
        for opnd in (a, b):
            src = supernode if opnd in nodes else opnd
            if v not in adj[src]:
                adj[src].add(v)
                indeg[v] += 1
    for inp in expected_inputs:
        if supernode not in adj[inp]:
            adj[inp].add(supernode)
            indeg[supernode] += 1

    queue = deque(v for v, deg in indeg.items() if deg == 0)
    visited_count = 0
    while queue:
        cur = queue.popleft()
        visited_count += 1
        for nxt in adj[cur]:
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                queue.append(nxt)
    if visited_count != len(vertices):
        raise ValueError("Cycle detected in contracted DAG after collapsing region")

    region_size = len(nodes)
    input_count = len(expected_inputs)
    output_count = len(expected_outputs)
    expected_slack = region_size - 1 - output_count
    expected_target_count = len(nodes & set(puzzle.targets))

    if type(contract["slack"]) is not int or contract["slack"] != expected_slack:
        raise ValueError(
            f"Contract slack mismatch: expected {expected_slack} "
            f"(region_size {region_size} - 1 - output_count {output_count}), got {contract['slack']!r}"
        )
    if type(contract["target_count"]) is not int or contract["target_count"] != expected_target_count:
        raise ValueError(
            f"Contract target_count mismatch: expected {expected_target_count}, "
            f"got {contract['target_count']!r}"
        )

    if "region_size" in contract and contract["region_size"] != region_size:
        raise ValueError(
            f"Contract region_size mismatch: expected {region_size}, got {contract['region_size']!r}"
        )
    if "input_count" in contract and contract["input_count"] != input_count:
        raise ValueError(
            f"Contract input_count mismatch: expected {input_count}, got {contract['input_count']!r}"
        )
    if "output_count" in contract and contract["output_count"] != output_count:
        raise ValueError(
            f"Contract output_count mismatch: expected {output_count}, got {contract['output_count']!r}"
        )

    return {
        "puzzle_id": puzzle.id,
        "region_size": region_size,
        "input_count": input_count,
        "output_count": output_count,
        "target_count": expected_target_count,
        "slack": expected_slack,
        "inputs": sorted(expected_inputs),
        "outputs": sorted(expected_outputs),
        "external_consumers": [list(pair) for pair in sorted(expected_external)],
        "convex": True,
        "acyclic": True,
        "valid": True,
    }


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


def _write_portfolio_csv(path: Path, order: list[str], programs: dict[str, list[list[Any]]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fp:
        writer = csv.writer(fp)
        writer.writerow(["id", "program"])
        for pid in order:
            encoded = json.dumps(programs[pid], separators=(",", ":"), ensure_ascii=False)
            writer.writerow([pid, encoded])


def consolidate_g10_portfolios(
    manifest_path: str | Path,
    improved_by_dataset: dict[str, dict[str, Any]] | None,
    out_dir: str | Path,
) -> dict[str, Any]:
    """Consolidate G10 candidates onto frozen G9 baselines with full independent auditing.

    - Starts from frozen G9 baselines (practice: 31,323 / 200; scored: 12,372 / 97).
    - Audits every candidate via validate_program_g10; rejects invalid programs,
      excluded tkm2261 IDs, unknown IDs, or regressions (len(cand) >= len(base)).
    - Writes portfolios/practice.csv and portfolios/scored.csv.
    - Runs external `python3 validate_submission.py <csv> --puzzles <puzzles_csv>` on both.
    - Confirms baseline SHA-256 immutability before and after consolidation.
    - Writes portfolios/verification.json.
    """
    mpath = Path(manifest_path)
    repo_root = _resolve_repo_root(mpath)
    manifest = json.loads(mpath.read_text(encoding="utf-8"))
    baselines = manifest["baselines"]

    provenance_before = verify_g10_provenance(mpath)
    excluded_ids = set(provenance_before["excluded_ids"])

    out_path = Path(out_dir)
    portfolios_dir = out_path if out_path.name == "portfolios" else out_path / "portfolios"
    portfolios_dir.mkdir(parents=True, exist_ok=True)

    candidates_map = improved_by_dataset or {}
    dataset_specs = {
        "practice": {
            "puzzles_path": repo_root / baselines["practice_puzzles"],
            "baseline_path": repo_root / baselines["practice_portfolio"],
            "expected_count": int(baselines["practice_count"]),
            "expected_total": int(baselines["practice_total"]),
        },
        "scored": {
            "puzzles_path": repo_root / baselines["scored_puzzles"],
            "baseline_path": repo_root / baselines["scored_portfolio"],
            "expected_count": int(baselines["scored_eligible_count"]),
            "expected_total": int(baselines["scored_total"]),
        },
    }

    validator_script = repo_root / "validate_submission.py"
    dataset_reports: dict[str, Any] = {}

    for ds_name, spec in dataset_specs.items():
        order, puzzles = _load_puzzles_csv(spec["puzzles_path"])
        base_programs = _load_portfolio_csv(spec["baseline_path"])

        if len(order) != spec["expected_count"] or set(order) != set(base_programs.keys()):
            raise ValueError(f"Baseline coverage mismatch for {ds_name}")
        if set(order) & excluded_ids:
            raise ValueError(f"Excluded IDs present in {ds_name} puzzles")

        baseline_total = sum(len(base_programs[pid]) for pid in order)
        if baseline_total != spec["expected_total"]:
            raise ValueError(
                f"Baseline total mismatch for {ds_name}: "
                f"expected {spec['expected_total']}, got {baseline_total}"
            )

        final_programs = {pid: base_programs[pid] for pid in order}
        accepted: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []

        for pid, cand in (candidates_map.get(ds_name) or {}).items():
            if pid in excluded_ids:
                rejected.append({"id": pid, "reason": "excluded_tkm2261_id"})
                continue
            if pid not in puzzles:
                rejected.append({"id": pid, "reason": "unknown_puzzle_id"})
                continue
            try:
                audit = validate_program_g10(puzzles[pid], cand)
            except Exception as exc:
                rejected.append({"id": pid, "reason": f"invalid_program: {exc}"})
                continue

            cand_list = json.loads(cand) if isinstance(cand, str) else cand
            base_len = len(base_programs[pid])
            cand_len = len(cand_list)
            if cand_len >= base_len:
                rejected.append(
                    {
                        "id": pid,
                        "reason": "regression_or_no_improvement",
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

        out_csv = portfolios_dir / f"{ds_name}.csv"
        _write_portfolio_csv(out_csv, order, final_programs)

        cmd = [
            sys.executable,
            str(validator_script),
            str(out_csv),
            "--puzzles",
            str(spec["puzzles_path"]),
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
                f"External validator output mismatch for {ds_name}: "
                f"expected {expected_stdout!r}, got {proc.stdout.strip()!r}"
            )

        dataset_reports[ds_name] = {
            "puzzles_path": str(spec["puzzles_path"]),
            "baseline_path": str(spec["baseline_path"]),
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

    # Confirm baseline SHA-256 immutability after consolidation.
    provenance_after = verify_g10_provenance(mpath)
    if provenance_before["verified_files"] != provenance_after["verified_files"]:
        raise RuntimeError("Baseline SHA-256 changed during consolidation")

    verification = {
        "run_id": manifest.get("run_id"),
        "manifest_path": str(mpath.resolve()),
        "baselines_immutable": True,
        "verified_baseline_sha256": provenance_after["verified_files"],
        "excluded_source": provenance_after["excluded_source"],
        "excluded_count": provenance_after["excluded_count"],
        "datasets": dataset_reports,
    }

    verification_path = portfolios_dir / "verification.json"
    verification_path.write_text(json.dumps(verification, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return verification

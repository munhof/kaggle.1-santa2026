"""Experimental exact regional synthesis on immutable G8 arithmetic primitives."""

from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import resource
import subprocess
from tempfile import NamedTemporaryFile
from time import process_time

from elf_calculator.constructors.elf_baselines import Builder, Puzzle, validate
from experiments.research_coordination.runs.cycle_g8_exact01.branch_bound import bb_runner
from experiments.research_coordination.runs.cycle_g9_regional01.regional_synthesis.cpu_control import (
    source_with_cpu_deadline,
)

HERE = Path(__file__).resolve().parent
PATCH = HERE / "target_closure.inc"
FLAGS = ("-O3", "-std=c++20", "-Wall", "-Wextra")
MAX_NATIVE_INTEGER = (1 << 63) - 1


def _replace_once(source, anchor, replacement):
    if source.count(anchor) != 1:
        raise ValueError("Unexpected G8 source layout. Audit the patch before running.")
    return source.replace(anchor, replacement, 1)


def prepare(mode="g9"):
    """Build G9 or the unchanged G8 search with the same CPU watchdog."""
    if mode not in ("g8", "g9"):
        raise ValueError("Unknown search mode")
    source = source_with_cpu_deadline(bb_runner.SRC_PATH.read_text())
    # Include work done by the native constructor when metering both searches.
    source = _replace_once(source, "    ExactBBSolver solver;",
                           "    const std::clock_t process_start = std::clock();\n"
                           "    ExactBBSolver solver;\n    solver.cpu_start = process_start;")
    source = _replace_once(source, "        cpu_start = std::clock();\n", "")
    if mode == "g9":
        signature = "    bool dfs(int depth, int depth_limit, uint64_t missing_mask) {"
        source = _replace_once(source, signature, PATCH.read_text() + "\n" + signature.replace("dfs(", "dfs_open("))
        # Saturated states cannot execute another output until an auxiliary is inserted.
        begin = source.index("        // Exact 1-step check")
        end = source.index("        // General case", begin)
        source = source[:begin] + (
            "        if (rem_targets == rem_budget) return false;\n"
            "        if (tt_lookup(rem_budget)) return false;\n\n"
        ) + source[end:]
        marker = '        std::cout << "\\"tt_hits\\":" << tt_hits << ",";'
        source = _replace_once(source, marker, marker +
                               '\n        std::cout << "\\"forced_targets\\":" << forced_targets << ",";')
    key = sha256(source.encode()).hexdigest()[:16]
    binary = HERE / f"exact_regional_{mode}_{key}"
    if not binary.exists():
        with NamedTemporaryFile(dir=HERE, mode="w", suffix=".cpp") as cpp:
            cpp.write(source)
            cpp.flush()
            with NamedTemporaryFile(dir=HERE, suffix=".bin") as out:
                temporary = Path(out.name + ".exec")
            try:
                subprocess.run(["g++", *FLAGS, cpp.name, "-o", str(temporary)], check=True)
                temporary.replace(binary)
            finally:
                temporary.unlink(missing_ok=True)
    return binary


def _cpu():
    children = resource.getrusage(resource.RUSAGE_CHILDREN)
    return process_time() + children.ru_utime + children.ru_stime


def _key(inputs, outputs, limit, cap, mode):
    paths = [bb_runner.SRC_PATH, PATCH, Path(__file__), HERE / "cpu_control.py"]
    revision = [sha256(p.read_bytes()).hexdigest() for p in paths]
    return sha256(json.dumps([inputs, outputs, limit, cap, mode, revision]).encode()).hexdigest()


def _result(status, reason, lower_bound, start, **fields):
    result = dict(status=status, reason=reason, scope="regional_value_dag", path=None,
                  lower_bound=lower_bound, cpu_seconds=_cpu()-start, states_explored=0,
                  forced_targets=0)
    result.update(fields)
    return result


def _native(binary, inputs, outputs, limit, cap, seconds, minimum):
    return json.loads(subprocess.run(
        [str(binary), "--limit", str(limit), "--max-steps", str(cap), "--min-steps", str(minimum),
         "--time-limit", f"{seconds:.6f}", "--seeds", ",".join(map(str, inputs)),
         "--targets", ",".join(map(str, outputs)), "--mode", "exact"],
        capture_output=True, text=True, check=True,
    ).stdout)


def _solve(inputs, outputs, limit, strict_max_ops, seconds, checkpoint, mode):
    start = _cpu()
    inputs, outputs = list(inputs), list(outputs)
    if (type(limit) is not int or limit < 1 or type(strict_max_ops) is not int
            or strict_max_ops < 0 or not isfinite(seconds) or seconds < 0):
        raise ValueError("Invalid synthesis limit, cutoff or budget")
    if any(type(value) is not int or not 1 <= value <= limit for value in inputs + outputs):
        raise ValueError("Regional value outside arithmetic domain")
    inputs, outputs = sorted(set(inputs)), sorted(set(outputs))
    minimum = len(set(outputs)-set(inputs))
    key = _key(inputs, outputs, limit, strict_max_ops, mode)
    if checkpoint is not None:
        if checkpoint["contract_sha256"] != key:
            raise ValueError("Checkpoint does not match contract or solver")
        depth = checkpoint["min_steps"]
        if type(depth) is not int or not minimum <= depth <= strict_max_ops:
            raise ValueError("Checkpoint depth outside search")
        minimum = depth

    if minimum == 0:
        return _result("SAT", "all_outputs_available", 0, start, path=[])
    if not inputs:
        return _result("UNSAT", "no_operands", strict_max_ops+1, start)
    if minimum > strict_max_ops:
        return _result("UNSAT", "distinct_missing_outputs_bound", minimum, start)
    if limit > MAX_NATIVE_INTEGER:
        return _result("UNKNOWN", "signed_64_bit_backend_limit", minimum, start)
    if len(inputs) > 48:
        return _result("UNKNOWN", "native_register_workspace", minimum, start)
    native_cap = min(strict_max_ops, 48-len(inputs))
    if minimum > native_cap:
        return _result("UNKNOWN", "native_register_workspace", minimum, start)
    if seconds == 0:
        return _result("TIME_LIMIT", "no_search_budget", minimum, start,
                       checkpoint=dict(contract_sha256=key, min_steps=minimum))
    # Compilation is setup; report it explicitly when done lazily.
    before_setup = _cpu()
    binary = prepare(mode)
    setup_cpu = _cpu()-before_setup
    if not binary.is_file():
        return _result("UNKNOWN", "g8_binary_unavailable", minimum, start)
    remaining = seconds - (_cpu()-start-setup_cpu)
    if remaining <= 0:
        return _result("TIME_LIMIT", "wrapper_budget", minimum, start,
                       checkpoint=dict(contract_sha256=key, min_steps=minimum), setup_cpu=setup_cpu)
    try:
        raw = _native(binary, inputs, outputs, limit, native_cap, remaining, minimum)
    except (subprocess.CalledProcessError, json.JSONDecodeError) as exc:
        return _result("UNKNOWN", str(exc), minimum, start, setup_cpu=setup_cpu)
    status = raw["status"]
    path = None
    lower_bound = max(minimum, raw["lower_bound"])
    if status == "SAT":
        puzzle = Puzzle("regional", inputs, outputs, limit)
        program = raw["program"]
        validate(puzzle, program)
        builder = Builder(puzzle)
        path = []
        for operation, i, j, dest in program:
            a, b = builder.memory[i], builder.memory[j]
            builder.emit(operation, i, j, dest)
            path.append([builder.memory[dest], operation, a, b])
        if len(path) > strict_max_ops or len(path) < minimum:
            raise ValueError("Native witness violates cutoff or resumed lower bound")
        # Iterative deepening starts at a theorem or a trusted completed-depth checkpoint.
        lower_bound = len(path)
    elif status == "UNSAT" and native_cap < strict_max_ops and lower_bound <= strict_max_ops:
        status = "UNKNOWN"
    resume = (dict(contract_sha256=key, min_steps=lower_bound)
              if status == "TIME_LIMIT" and lower_bound <= strict_max_ops else None)
    result = _result(status, "native_register_workspace" if status == "UNKNOWN" else "native",
                     lower_bound, start, path=path, checkpoint=resume,
                     states_explored=raw["states_explored"], forced_targets=raw.get("forced_targets", 0),
                     native_cpu=raw["cpu_seconds"], native_wall=raw["wall_seconds"],
                     setup_cpu=setup_cpu, tt_hits=raw["tt_hits"], searched_cutoff=native_cap)
    return result


def solve(inputs, outputs, limit, strict_max_ops, seconds, *, checkpoint=None):
    """Search with target closure. strict_max_ops is the inclusive cutoff k - 1."""
    return _solve(inputs, outputs, limit, strict_max_ops, seconds, checkpoint, "g9")


def solve_g8(inputs, outputs, limit, strict_max_ops, seconds, *, checkpoint=None):
    """Run the G8 search with the same CPU watchdog as G9."""
    return _solve(inputs, outputs, limit, strict_max_ops, seconds, checkpoint, "g8")

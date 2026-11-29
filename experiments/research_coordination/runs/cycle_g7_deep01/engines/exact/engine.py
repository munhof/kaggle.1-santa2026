"""G7 exact adapter: persistent tiny BFS and disjoint finite-bank MILP scopes."""
from collections import Counter, defaultdict, deque
from functools import lru_cache
from hashlib import sha256
from itertools import combinations_with_replacement
import json
import os
from pathlib import Path
import sys
from time import process_time

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from scripts.experimental_recipe_transfer import _operations


HERE = Path(__file__).resolve().parent
RUN = HERE.parents[1]
ROOT = RUN.parents[3]
G6 = RUN.parent / "cycle_g6a_7wdnoib5"
G6B = RUN.parent / "cycle_g6b_a7c4e2b9"
VERSION = sha256(Path(__file__).read_bytes()).hexdigest()
PROVEN = frozenset(("INFEASIBLE", "OPTIMAL"))
LIMITED = frozenset(("TIME_LIMIT", "FEASIBLE_NOT_PROVEN", "PREPROCESS_LIMIT"))


def digest(obj):
    return sha256(json.dumps(obj, separators=(",", ":"), sort_keys=True).encode()).hexdigest()


@lru_cache(maxsize=1)
def backend():
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    if Path("/tmp/santa-cycle-milp").is_dir():
        sys.path.append("/tmp/santa-cycle-milp")
    sys.path[:0] = [str(G6 / "milp"), str(G6B / "iterative_milp")]
    from run_g6_milp import graph_key, load_banks, source_paths, trace_program
    from joint_milp import compile_candidate, rules_to_pool, solve_global_milp
    return (graph_key, load_banks, source_paths, trace_program, compile_candidate,
            rules_to_pool, solve_global_milp)


@lru_cache(maxsize=1)
def archived_rules():
    """Read only historical banks listed and hashed in the sealed G6-A scored run."""
    import csv

    graph_key, load_banks, source_paths, *_ = backend()
    current = json.loads((RUN / "manifest.json").read_text())
    selected = set(current["ids"])
    if selected & set(current["blocked"]):
        raise ValueError("forbidden puzzle in exact cohort")
    known = json.loads((G6 / "milp/scored/manifest.json").read_text())["input_sha256"]
    path_to_label = {str(path.relative_to(ROOT)): label for label, path in source_paths("scored")}
    paths = []
    for relative, expected in sorted(known.items()):
        if "bank.jsonl" not in relative:
            continue
        path = ROOT / relative
        if sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"archive hash mismatch: {relative}")
        paths.append((path_to_label[relative], path))
    with (ROOT / current["puzzles"]).open(newline="") as stream:
        puzzles = {r["id"]: Puzzle.from_dict(r) for r in csv.DictReader(stream) if r["id"] in selected}
    if puzzles.keys() != selected:
        raise ValueError("frozen puzzle scope mismatch")
    graphs, metrics, hashes = load_banks(puzzles, selected, paths)
    if any(key.startswith("invalid ") for key in metrics):
        raise ValueError(f"invalid archived producer bank: {metrics}")
    rules = {pid: frozenset(rule for label, gs in by_family.items()
                            if label in {"historical", "G5-A", "G5-B", "G6-A", "G6-B"}
                            for graph, _ in gs.values() for rule in graph_key(graph))
             for pid, by_family in graphs.items()}
    return rules, hashes


def input_pool(puzzle, incumbent):
    _, _, _, trace_program, _, rules_to_pool, _ = backend()
    _, alternative = trace_program(puzzle, incumbent)
    rules, hashes = archived_rules()
    all_rules = {(v, *r) for v, rs in alternative.items() for r in rs}
    all_rules.update(rules.get(puzzle.id, ()))
    pool = rules_to_pool(all_rules, puzzle)
    return pool, digest(hashes)


def contract_pool(puzzle, pool, restrictions):
    """Delete producers lacking any seed proof, then keep the backwards goal cone."""
    allowed = dict(pool)
    allowed.update((v, [tuple(r) for r in recipes]) for v, recipes in restrictions)
    seeds = set(puzzle.starting_values)
    reached = set(seeds)
    waiting = defaultdict(list)
    queue = deque()
    for value, recipes in allowed.items():
        for op, a, b in recipes:
            missing = {a, b} - seeds
            if not missing:
                queue.append(value)
            else:
                task = [value, len(missing)]
                for operand in missing:
                    waiting[operand].append(task)
    while queue:
        value = queue.popleft()
        if value in reached:
            continue
        reached.add(value)
        for task in waiting.get(value, ()):
            task[1] -= 1
            if task[1] == 0:
                queue.append(task[0])
    pending = list(set(puzzle.targets) - seeds)
    live = {}
    while pending:
        value = pending.pop()
        if value in live or value not in reached:
            continue
        rules = [r for r in allowed.get(value, ()) if r[1] in reached and r[2] in reached]
        live[value] = rules
        pending.extend(operand for _, a, b in rules for operand in (a, b) if operand not in seeds)
    return live


def branch(hull, goals, restrictions):
    """Every solution chooses exactly one producer for a non-seed goal."""
    alternatives = [(len(hull.get(v, ())), v) for v in goals]
    count, pivot = max(alternatives, default=(0, 0))
    if count < 2:
        return None
    recipes = hull[pivot]
    old = [d for d in restrictions if d[0] != pivot]
    halves = (recipes[:count // 2], recipes[count // 2:])
    return [old + [[pivot, [list(r) for r in group]]] for group in halves]


def solve(puzzle, pool, cutoff, seconds):
    return backend()[-1](puzzle, pool, cutoff, seconds)


def outcome(state, status, states=0, dags=(), programs=(), **metrics):
    state["status"] = status
    return dict(state=state, status=status, states=states, dags=list(dags), programs=list(programs),
                metrics=metrics)


def executable(puzzle, path):
    slots = {v: i for i, v in enumerate(puzzle.starting_values)}
    instructions = []
    for offset, (value, op, a, b) in enumerate(path, len(puzzle.starting_values)):
        instructions.append([op, slots[a], slots[b], offset])
        slots[value] = offset
    validate(puzzle, instructions)
    return instructions


def tiny_step(puzzle, cutoff, state, expired):
    """Exact for instruction counts fitting in an append-only 48-register trace."""
    state = state or dict(depth=0, layer=[[]], cursor=0, next_layer={})
    if state.get("status") in PROVEN:
        return outcome(state, state["status"], mode="full_arithmetic")
    seeds = set(puzzle.starting_values)
    targets = set(puzzle.targets)
    visits = 0
    while not expired():
        if state["cursor"] == len(state["layer"]):
            if not state["next_layer"]:
                return outcome(state, "INFEASIBLE", visits, mode="full_arithmetic", cutoff=cutoff)
            state.update(layer=list(state["next_layer"].values()), depth=state["depth"] + 1,
                         cursor=0, next_layer={})
        path = state["layer"][state["cursor"]]
        state["cursor"] += 1
        visits += 1
        available = seeds | {row[0] for row in path}
        missing = targets - available
        if not missing and len(path) <= cutoff:
            program = executable(puzzle, path)
            state.update(best_dag=path, best_program=program)
            return outcome(state, "OPTIMAL", visits, [path], [program],
                           mode="full_arithmetic", cutoff=cutoff)
        slots = cutoff - state["depth"]
        if len(missing) > slots:
            continue
        for a, b in combinations_with_replacement(sorted(available), 2):
            for value, recipe in _operations(a, b, puzzle.value_limit):
                if value in available or (len(missing) == slots and value not in missing):
                    continue
                key = ",".join(map(str, sorted(available | {value})))
                state["next_layer"].setdefault(key, path + [[value, *recipe]])
    return outcome(state, "ACTIVE", visits, mode="full_arithmetic", cutoff=cutoff,
                   depth=state["depth"], pending=len(state["layer"])-state["cursor"])


def milp_step(puzzle, incumbent, state, seconds, started):
    pool, archive = input_pool(puzzle, incumbent)
    signature = digest([archive, pool])
    if state.get("bank_hash", signature) != signature:
        raise ValueError("exact checkpoint incompatible with producer bank")
    state.setdefault("bank_hash", signature)
    state.setdefault("pending", [[]])
    state.setdefault("counts", {})
    state.setdefault("calls", 0)
    mode = "finite_producer_bank"
    cutoff = len(incumbent)-1
    if not state["pending"]:
        return outcome(state, state["status"], mode=mode, cutoff=cutoff, scopes=state["counts"])
    restrictions = state["pending"][0]
    hull = contract_pool(puzzle, pool, restrictions)
    rules = sum(len(rs) for rs in hull.values())
    fixed = dict(mode=mode, cutoff=cutoff, pool_rules=sum(len(rs) for rs in pool.values()),
                 pruned_pool_rules=rules, affinity="one thread", archive_sha256=archive,
                 model_restart=True)
    remaining = seconds - (process_time() - started)
    if remaining <= 0:
        return outcome(state, "PREPROCESS_LIMIT", pending_scopes=len(state["pending"]), **fixed)
    graph, solver = solve(puzzle, hull, cutoff, remaining)
    status = solver["milp_status"]
    state["calls"] += 1
    counts = Counter(state["counts"])
    counts[status] += 1
    state["counts"] = dict(counts)
    children = None
    if status in PROVEN:
        state["pending"].pop(0)
    elif status in LIMITED:
        children = branch(hull, set(puzzle.targets)-set(puzzle.starting_values), restrictions)
        if children is not None:
            state["pending"].pop(0)
            state["pending"].extend(children)
        elif len(state["pending"]) > 1:
            state["pending"].append(state["pending"].pop(0))
    dags = []
    programs = []
    if graph is not None:
        dag = [list(row) for row in sorted((v, *r) for v, r in graph.items())]
        if len(dag) < len(state.get("best_dag", incumbent)):
            state["best_dag"] = dag
        dags.append(dag)
        # Keep the shared evaluator as the primary compiler. A remaining slice
        # permits S0/S1/S3 within this line, so throughput and physical yield are visible.
        spare = seconds - (process_time() - started)
        if spare > 0.05:
            code, winner, _, _ = backend()[4](puzzle, incumbent, graph, s4_seconds=min(0.3, spare/2))
            solver["scheduler"] = winner
            if len(code) < len(state.get("best_program", incumbent)):
                validate(puzzle, code)
                state["best_program"] = code
                programs.append(code)
    if not state["pending"]:
        status = "OPTIMAL" if counts["OPTIMAL"] else "INFEASIBLE"
    elif status in PROVEN:
        status = "ACTIVE"
    return outcome(state, status, 1, dags, programs, pending_scopes=len(state["pending"]),
                   partitioned=children is not None, scopes=state["counts"], solver=solver, **fixed)


def step(puzzle, incumbent, seed, state, seconds):
    started = process_time()
    validate(puzzle, incumbent)
    if seconds <= 0:
        raise ValueError("exact budget must be positive")
    key = digest([puzzle.id, puzzle.starting_values, puzzle.targets, puzzle.value_limit,
                  puzzle.registers, incumbent, seed, VERSION])
    if state and state.get("key") != key:
        raise ValueError("exact checkpoint incompatible with puzzle, incumbent, seed or code")
    cutoff = len(incumbent) - 1
    if cutoff <= 3 and len(puzzle.starting_values) + max(0, cutoff) <= puzzle.registers:
        result = tiny_step(puzzle, cutoff, state, lambda: process_time() - started >= seconds)
    else:
        result = milp_step(puzzle, incumbent, state or {}, seconds, started)
    result["state"]["key"] = key
    return result

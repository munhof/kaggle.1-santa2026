"""Single-call HiGHS control on the frozen G7 scored_0989 bank."""
import argparse
import csv
from hashlib import sha256
import json
import os
from pathlib import Path
from resource import RUSAGE_SELF, getrusage
import sys
from time import perf_counter, process_time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["OMP_NUM_THREADS"] = "1"

from engine import ROOT, RUN, backend, contract_pool, digest, input_pool, solve
from elf_calculator.constructors.elf_baselines import Puzzle, validate


PID = "scored_0989"
CPU_BUDGET = 60.0
SNAPSHOT = RUN / "benchmarks/t2_snapshot" / f"{PID}_exact.json"
T2_SUMMARY = HERE.parent / "t2_summary.json"


def hash_file(path):
    return sha256(path.read_bytes()).hexdigest()


def checked_input():
    manifest = json.loads((RUN / "manifest.json").read_text())
    if PID not in manifest["ids"] or PID in manifest["blocked"]:
        raise ValueError("Puzzle outside frozen cohort")
    for field in ("puzzles", "baseline"):
        if hash_file(ROOT / manifest[field]) != manifest["sha256"][manifest[field]]:
            raise ValueError(f"Changed frozen {field}")
    sources = json.loads((HERE.parent / "manifest.json").read_text())["hashes"]
    for relative, expected in sources.items():
        if not relative.endswith(".jsonl") and hash_file(ROOT / relative) != expected:
            raise ValueError(f"Changed exact input or code: {relative}")
    snap = json.loads(SNAPSHOT.read_text())
    row = next(item for item in json.loads(T2_SUMMARY.read_text()) if item["puzzle_id"] == PID)
    if snap["puzzle_id"] != PID or snap["engine"] != "exact" or snap["seed"] != manifest["seed"]:
        raise ValueError("Mismatched exact checkpoint")
    if snap["cpu_seconds"] != row["cpu"]:
        raise ValueError("Mismatched T2 CPU")
    with (ROOT / manifest["puzzles"]).open(newline="") as stream:
        puzzle = next(Puzzle.from_dict(r) for r in csv.DictReader(stream) if r["id"] == PID)
    with (ROOT / manifest["baseline"]).open(newline="") as stream:
        program = next(json.loads(r["program"]) for r in csv.DictReader(stream) if r["id"] == PID)
    validate(puzzle, program)
    if digest(program) != snap["baseline_hash"] or len(program)-1 != row["engine_metrics"]["cutoff"]:
        raise ValueError("Mismatched incumbent or cutoff")
    return puzzle, program, snap, row


def check_bank(pool, archive, snapshot):
    if digest([archive, pool]) != snapshot["state"]["bank_hash"]:
        raise ValueError("Changed original producer bank")


def fresh_output(path, value):
    with path.open("x") as fp:
        json.dump(value, fp, indent=2)
        fp.write("\n")


def evaluate(puzzle, program, snapshot, cpu_seconds, started=None):
    start = process_time() if started is None else started
    pool, archive = input_pool(puzzle, program)
    check_bank(pool, archive, snapshot)
    hull = contract_pool(puzzle, pool, [])
    prep_cpu = process_time()-start
    remaining = cpu_seconds-prep_cpu
    if remaining <= 0:
        raise ValueError("CPU budget exhausted during preparation")
    cutoff = len(program)-1
    solver_start, wall_start = process_time(), perf_counter()
    graph, info = solve(puzzle, hull, cutoff, remaining)
    solver_cpu = process_time()-solver_start
    solver_wall = perf_counter()-wall_start
    witness = None
    if graph is not None:
        dag = [list(rule) for rule in sorted((v,*r) for v,r in graph.items())]
        witness = {"dag_recipes": dag, "dag_nodes": len(graph), "program": None}
        spare = cpu_seconds-(process_time()-start)
        if spare > 0.05:
            compiled, winner, _, _ = backend()[4](puzzle, program, graph, s4_seconds=min(0.3, spare/2))
            validate(puzzle, compiled)
            witness.update(program=compiled, scheduler=winner, physical_steps=len(compiled),
                           savings=len(program)-len(compiled), replay="PASS")
    return dict(puzzle_id=puzzle.id, baseline=len(program), cutoff=cutoff, calls=1, restrictions=[],
                budget_cpu_s=cpu_seconds, requested_wrapper_s=remaining,
                pool_sha256=digest([archive, pool]), archive_sha256=archive,
                start_pool_rules=sum(map(len,pool.values())), solve_pool_rules=sum(map(len,hull.values())),
                prep_cpu_s=prep_cpu, solve_cpu_s=solver_cpu, solve_wall_s=solver_wall,
                total_cpu_s=process_time()-start, rss_kib=getrusage(RUSAGE_SELF).ru_maxrss,
                solver=info, witness=witness)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", help="execute one 60 s capped continuous solve")
    args = parser.parse_args()
    puzzle, program, checkpoint, comparison = checked_input()
    if not args.run:
        print(f"Frozen {PID}: baseline {len(program)}, cutoff {len(program)-1}, authorized budget {CPU_BUDGET:g} s")
        return
    output = HERE / "metrics.json"
    if output.exists():
        raise FileExistsError(output)
    record = evaluate(puzzle, program, checkpoint, CPU_BUDGET, started=0.0)
    record["partitioned_t2"] = comparison
    record["inputs_sha256"] = {str(path.relative_to(ROOT)): hash_file(path)
                               for path in (Path(__file__), SNAPSHOT, T2_SUMMARY, RUN/"manifest.json")}
    fresh_output(output, record)
    print(output)


if __name__ == "__main__":
    main()

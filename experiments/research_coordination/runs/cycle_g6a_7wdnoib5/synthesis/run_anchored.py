"""Generate paired experimental synthesis banks for one frozen cohort."""
import argparse
import csv
import hashlib
import json
import platform
import resource
import subprocess
from collections import Counter, defaultdict
from pathlib import Path
from time import process_time

from elf_calculator.constructors.elf_baselines import Puzzle
from elf_calculator.optimizers.elf_partial import recipes
from scripts.validate_submission import verify

from anchored import (closure, compose, graft, graph_rows, metrics, producer_signature,
                      recipe_map, regional_plan)


HERE = Path(__file__).resolve().parent
SHARED = HERE.parent
ROOT = SHARED.parents[3]
BINARY_FILES = dict(A="g5a_scaffolds/g5a_constructor", B="g5b_hubs/g5b_constructor")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def short_id(*values):
    return hashlib.sha256(json.dumps(values, separators=(",", ":")).encode()).hexdigest()[:20]


def jobs_for_size(rows, per_size):
    count = Counter()
    for row in rows:
        key = row["puzzle_id"], len(row["goals"])
        if count[key] < per_size:
            count[key] += 1
            yield row


def total_cpu():
    children = resource.getrusage(resource.RUSAGE_CHILDREN)
    return process_time() + children.ru_utime + children.ru_stime


def invoke(binary, kind, available, targets, p, max_nodes, seconds, seed):
    targets = sorted(set(targets) - set(available))
    if not targets:
        yield "terminal_only", {}
        return
    seeds = f"{len(available)} " + " ".join(map(str, available))
    goals = f"{len(targets)} " + " ".join(map(str, targets))
    if kind == "A":
        payload = (f"LIMIT {p.value_limit}\nSEEDS {seeds}\nTARGETS {goals}\n"
                   f"MAX_NODES {max_nodes}\nSECONDS {seconds}\nSEED {seed}\n")
        field = "recipes"
    else:
        if p.value_limit > (1 << 63) - 1:
            raise ValueError("unsupported_native_int64")
        payload = f"{p.value_limit} {max_nodes} {seconds} {seed}\n{seeds}\n{goals}\n"
        field = "dag_recipes"
    proc = subprocess.run(
        [binary], input=payload, check=True, text=True, capture_output=True,
        timeout=max(0.4, seconds * 5 + 0.25),
    )
    for line in proc.stdout.splitlines():
        row = json.loads(line)
        yield row["strategy"], recipe_map(row[field], p.value_limit)


def candidates(p, incumbent, region, kind, mode, variant, binary, args, seed):
    start = total_cpu()
    anchors = set(region["frontier"]) if mode else set()
    available = sorted(set(p.starting_values) | anchors)
    max_nodes = min(4096, len(region["removed"]) + args.margin)
    goals = set(region["outputs"])
    if variant == "projected":
        helper_targets, terminal = regional_plan(kind, available, goals, p.value_limit)
        skipped = not terminal
    else:
        helper_targets, terminal, skipped = goals, {}, False
    failures = Counter()
    accepted = {}
    emitted = 0
    if not skipped:
        try:
            for native_strategy, native in invoke(
                binary, kind, available, helper_targets, p, max_nodes, args.seconds, seed
            ):
                emitted += 1
                try:
                    graph, regional, used = graft(p, region, compose(native, terminal), anchors)
                except ValueError as exc:
                    failures[str(exc)] += 1
                    continue
                if len(regional) > max_nodes:
                    failures["regional_budget"] += 1
                    continue
                signature = producer_signature(graph)
                if signature == producer_signature(incumbent):
                    failures["incumbent_identity"] += 1
                    continue
                if signature in accepted:
                    failures["duplicate"] += 1
                    continue
                row = {
                    "puzzle_id": p.id,
                    "region_id": region["region_id"],
                    "constructor": kind,
                    "anchored": mode,
                    "strategy": f"{variant}/{native_strategy}",
                    "variant": variant,
                    "candidate_id": short_id(region["region_id"], kind, mode, sorted(signature)),
                    "dag_recipes": graph_rows(graph),
                    "regional_recipes": graph_rows(regional),
                    "used_frontier": sorted(used),
                    "metrics": metrics(incumbent, graph, regional, used, region),
                }
                accepted[signature] = row
        except subprocess.TimeoutExpired:
            failures["native_timeout"] += 1
        except subprocess.CalledProcessError:
            failures["native_process_error"] += 1
        except ValueError as exc:
            failures[str(exc)] += 1
    else:
        failures["no_terminal_projection"] += 1
    cpu = total_cpu() - start
    ordered = sorted(accepted.values(), key=lambda row: (
        row["metrics"]["global_nodes"], row["metrics"]["regional_nodes"],
        -row["metrics"]["multioutput_hubs"], row["candidate_id"],
    ))
    chosen = ordered[:args.cap]
    for row in chosen:
        row["metrics"]["generation_attempt_cpu_seconds"] = cpu
    event = {
        "puzzle_id": p.id, "region_id": region["region_id"], "constructor": kind,
        "anchored": mode, "variant": variant, "seed": seed,
        "goals": len(region["goals"]), "block_nodes": len(region["removed"]),
        "frontier_values": len(anchors), "max_nodes": max_nodes,
        "native_emitted": emitted, "valid_distinct": len(accepted),
        "retained": len(chosen), "failures": dict(failures), "cpu_seconds": cpu,
    }
    return chosen, event


def run(args):
    shared_file = SHARED / "manifest.json"
    manifest = json.loads(shared_file.read_text())
    spec = manifest["datasets"][args.dataset]
    if any(digest(ROOT / path) != expect for path, expect in spec["sha256"].items()):
        raise ValueError("Cohohorte modificada")
    if verify(ROOT / spec["puzzles"], ROOT / spec["baseline"]) != (spec["full_ids"], spec["full_baseline"]):
        raise ValueError("Baseline discrepante")
    with (ROOT / spec["puzzles"]).open() as stream:
        puzzles = {row["id"]: Puzzle.from_dict(row) for row in csv.DictReader(stream)}
    with (ROOT / spec["baseline"]).open() as stream:
        baselines = {row["id"]: json.loads(row["program"]) for row in csv.DictReader(stream)}
    ids = set(spec["ids"])
    if len(ids) != len(spec["ids"]) or ids & set(manifest["input_policy"]["excluded_ids"]):
        raise ValueError("IDs inesperados")
    if args.dataset == "scored" and ids != puzzles.keys():
        raise ValueError("La entrada puntuable debe contener la cohorte elegible exacta")
    region_file = SHARED / "macro" / (args.dataset + "_regions.jsonl")
    with region_file.open() as stream:
        regions = list(jobs_for_size((json.loads(line) for line in stream), args.per_size))
    by_id = defaultdict(list)
    for row in regions:
        if row["puzzle_id"] not in ids:
            raise ValueError("Región ajena a la cohorte")
        by_id[row["puzzle_id"]].append(row)
    binaries = {kind: ROOT / manifest["prior_g5"] / path for kind, path in BINARY_FILES.items()}
    sources = [Path(__file__), HERE/"anchored.py", HERE/"test_anchored.py", shared_file, region_file]
    sources.extend(binaries.values())
    sources.extend(p.with_suffix(".cpp") for p in binaries.values())
    sources.extend(ROOT / path for path in spec["sha256"])

    output = HERE / args.output if args.output else HERE
    if args.output:
        if output.parent != HERE:
            raise ValueError("Salida experimental fuera del área asignada")
        output.mkdir(exist_ok=False)
    dataset = args.dataset
    stem = lambda name: output / f"{dataset}_{name}"
    frozen = dict(
        dataset=dataset, ids=spec["ids"], protocol=vars(args), python=platform.python_version(),
        inputs_sha256={str(path.relative_to(ROOT)): digest(path) for path in sources},
        schedule="puzzle / region / family / variant / seed-only then anchored",
        shortlist="highest ranked contract of each actual size; ascending global, regional length",
        arm_budget="identical requested call deadlines, margin, caps, variants and restart seed",
        anchor_cost="surviving producers included in complete DAG from original seeds",
    )
    with stem("manifest.json").open("x") as stream:
        json.dump(frozen, stream, indent=2)
    start = total_cpu()
    distinct = defaultdict(set)
    totals = defaultdict(Counter)
    per_id = defaultdict(Counter)
    with stem("bank.jsonl").open("x", buffering=1) as bank, stem("events.jsonl").open("x", buffering=1) as events:
        for index, pid in enumerate(spec["ids"], 1):
            p = puzzles[pid]
            incumbent = closure(p.starting_values, p.targets, recipes(p, baselines[pid]))
            for region in by_id[pid]:
                for kind, binary in binaries.items():
                    for variant in ("direct", "projected"):
                        seed = int(short_id(args.seed, pid, region["region_id"], kind, variant)[:12], 16)
                        for mode in (False, True):
                            label = f"{kind}_{'anchored' if mode else 'seed_only'}"
                            rows, event = candidates(p, incumbent, region, kind, mode, variant, binary, args, seed)
                            events.write(json.dumps(event, separators=(",", ":")) + "\n")
                            counter = totals[label]
                            counter.update(attempts=1, emitted=event["native_emitted"],
                                           local_valid=event["valid_distinct"], cpu_seconds=event["cpu_seconds"])
                            per_id[pid].update(cpu_seconds=event["cpu_seconds"])
                            for reason, n in event["failures"].items():
                                counter[f"reject_{reason}"] += n
                            for row in rows:
                                key = (pid, tuple(sorted(map(tuple, row["dag_recipes"]))))
                                if key in distinct[label]:
                                    counter["duplicates_across_attempts"] += 1
                                    continue
                                distinct[label].add(key)
                                bank.write(json.dumps(row, separators=(",", ":")) + "\n")
                                shorter = row["metrics"]["global_structural_savings"] > 0
                                counter.update(candidates=1, with_frontier=bool(row["used_frontier"]),
                                               shorter=shorter, new_producers=row["metrics"]["new_producers"],
                                               locally_longer=row["metrics"]["regional_nodes"] > len(region["removed"]))
                                per_id[pid].update(candidates=1, shorter=shorter)
            if index % 10 == 0 or index == len(ids):
                print(f"{dataset}: {index}/{len(ids)}", flush=True)
    output_files = [stem("bank.jsonl"), stem("events.jsonl")]
    summary = {
        "ids": len(ids), "regions": len(regions), "size_counts": dict(Counter(len(r["goals"]) for r in regions)),
        "groups": {label: dict(counts) for label, counts in totals.items()},
        "by_id": dict(per_id), "cpu_seconds": total_cpu() - start,
        "rss_self_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        "rss_children_kib": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
        "outputs_sha256": {path.name: digest(path) for path in output_files},
    }
    with stem("summary.json").open("x") as stream:
        json.dump(summary, stream, indent=2)
    print(json.dumps({k: v for k, v in summary.items() if k != "by_id"}), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", choices=("practice", "scored"))
    parser.add_argument("--seconds", type=float, default=0.015)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--per-size", type=int, default=1)
    parser.add_argument("--cap", type=int, default=1)
    parser.add_argument("--margin", type=int, default=16)
    parser.add_argument("--output")
    options = parser.parse_args()
    if min(options.seconds, options.cap, options.per_size) <= 0 or options.margin < 0:
        parser.error("presupuesto inválido")
    run(options)

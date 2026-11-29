"""Freeze and resume a bounded set of G9 R1 depth checkpoints."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import resource
import sys
from time import process_time

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from region_integration import evaluate, make_region
from selective_m2 import HERE, ROOT, RUN, _digest, load_frozen


def choose_allocations(rows, limit=6):
    """Select one small control and favor established bounds in both cohorts."""
    if not 1 <= limit <= 6:
        raise ValueError("R2 supports between one and six allocations")
    candidates = {}
    for row in rows:
        if row["method"] != "G9":
            continue
        for trial in row.get("attempts", []):
            checkpoint = trial.get("checkpoint")
            if trial["status"] != "TIME_LIMIT" or not isinstance(checkpoint, dict):
                continue
            region = trial["region"]
            bound = trial["lower_bound"]
            slack = region["region_size"] - 1 - bound
            if (checkpoint.get("min_steps") != bound or slack < 0
                    or bound < region["output_count"] or not checkpoint.get("contract_sha256")):
                continue
            key = row["dataset"], row["puzzle_id"], region["region_id"]
            candidate = dict(dataset=key[0], puzzle_id=key[1], attempt=trial, slack=slack,
                             source=row.get("source"))
            prior = candidates.get(key)
            if prior is None or (slack, -trial["states_explored"], str(row.get("source"))) < (
                    prior["slack"], -prior["attempt"]["states_explored"], str(prior["source"])):
                candidates[key] = candidate

    def common(key):
        a = candidates[key]["attempt"]
        return a["region"]["input_count"], a["region"]["output_count"], key

    if not candidates:
        return []
    control = min(candidates, key=lambda k: (candidates[k]["attempt"]["region"]["region_size"], *common(k)))
    selected = [dict(candidates.pop(control), role="small_contract_control")]
    cohorts = Counter([control[0]])
    puzzles = {control[1]}
    while candidates and len(selected) < limit:
        key = min(candidates, key=lambda k: (k[1] in puzzles, cohorts[k[0]],
                                            candidates[k]["slack"], *common(k)))
        selected.append(dict(candidates.pop(key), role="promotion"))
        cohorts[key[0]] += 1
        puzzles.add(key[1])
    return selected


def _cpu():
    child = resource.getrusage(resource.RUSAGE_CHILDREN)
    return process_time() + child.ru_utime + child.ru_stime


def run(practice_sources, scored_sources, output, limit, seconds):
    sources = {"practice":practice_sources,"scored":scored_sources}
    cohorts = {key:load_frozen(key, log) for key,log in sources.items() if log}
    rows = [row for _,by_id,_,_ in cohorts.values() for per_id in by_id.values() for row in per_id]
    allocations = choose_allocations(rows, limit)
    all_selected = defaultdict(list)
    for item in allocations:
        all_selected[item["puzzle_id"]].append(item)
    sys.path.insert(0,str(RUN/"regional_synthesis"))
    from solver import solve
    output.mkdir()
    with (output/"allocations.json").open("x") as stream:
        json.dump(dict(policy="small contract control then balanced cohorts, slack and novelty by puzzle",
                       seconds_per_region=seconds, allocations=allocations),stream,indent=2)
    total = Counter()
    for dataset,(cases,_,paths,public_hash) in cohorts.items():
        destination = output/dataset
        destination.mkdir()
        source_paths = [*paths, Path(__file__), HERE/"test_resume_regional.py",
                        HERE/"selective_m2.py", output/"allocations.json",
                        RUN/"regional_synthesis"/"solver.py"]
        with (destination/"manifest.json").open("x") as stream:
            json.dump(dict(parameters=dict(phase=dataset,methods=["G9"],level="R2",seconds=seconds),
                           public_inputs_hash=public_hash, cases=[r["id"] for r in cases],
                           sha256={str(p.resolve().relative_to(ROOT)):_digest(p) for p in source_paths}),
                      stream,indent=2)
        with (destination/"results.jsonl").open("x",buffering=1) as stream:
            for row in cases:
                started = _cpu()
                p = Puzzle.from_dict(row["puzzle"])
                original = row["incumbent"]
                best = original
                attempts = []
                for item in all_selected[p.id]:
                    old = item["attempt"]
                    region = old["region"]
                    current = make_region(p,original,region["nodes"])
                    if any(current[k]!=region[k] for k in current):
                        raise ValueError("R1 contract no longer matches frozen baseline")
                    res = solve(region["inputs"],region["outputs"],p.value_limit,region["region_size"]-1,
                                seconds,checkpoint=old["checkpoint"])
                    trial = dict(region=region,**res,continuation=dict(
                        prior_status=old["status"],prior_bound=old["lower_bound"],role=item["role"],
                        source=item["source"],prior_cpu_seconds=old["cpu_seconds"],
                        prior_states_explored=old["states_explored"],
                        checkpoint=old["checkpoint"]))
                    if res.get("path") is not None:
                        try:
                            evaluation = evaluate(p,original,region,res["path"],s4_seconds=.1)
                            trial["evaluation"] = evaluation
                            if len(evaluation["program"])<len(best):
                                best = evaluation["program"]
                        except (ValueError, TypeError, KeyError, IndexError) as exc:
                            trial["integration_error"] = str(exc)
                    attempts.append(trial)
                    total[dataset+"_"+res["status"]] += 1
                validate(p,best)
                saved = len(original)-len(best)
                elapsed = _cpu()-started
                total.update(cpu_seconds=elapsed,physical_savings=saved)
                print(json.dumps(dict(id=p.id,puzzle_id=p.id,split=dataset,method="G9",class_=None,
                                      baseline=len(original),final=len(best),saved=saved,
                                      program=best if saved else None,
                                      status="COMPLETED" if attempts else "NOT_SELECTED",
                                      attempts=attempts,cpu_seconds=elapsed),
                                 separators=(",",":")),file=stream)
                if attempts:
                    print(dataset,p.id,[trial["status"] for trial in attempts],saved,flush=True)
    with (output/"summary.json").open("x") as stream:
        json.dump(dict(selected_regions=len(allocations),**total),stream,indent=2)
    print(dict(total),flush=True)


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--practice",type=Path,nargs="+")
    ap.add_argument("--scored",type=Path,nargs="+")
    ap.add_argument("--output",required=True)
    ap.add_argument("--limit",type=int,default=6)
    ap.add_argument("--seconds",type=float,default=5.)
    args=ap.parse_args()
    out=HERE/args.output
    if (not out.name.startswith("r2_") or out.parent!=HERE or not 0<args.seconds<=5
            or not 1<=args.limit<=6 or not (args.practice or args.scored)):
        ap.error("use new r2_* directory, between one and six jobs, up to five CPU seconds each")
    run(args.practice,args.scored,out,args.limit,args.seconds)


if __name__=="__main__":
    main()

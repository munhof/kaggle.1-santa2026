"""Verify inherited references and consolidate seed-only construction results."""
import argparse
import csv
import hashlib
import json
import os
import platform
import time
from pathlib import Path

from elf_calculator.constructors.elf_baselines import Puzzle
from experiments.competitive_solver.validator.validate_candidate import validate_candidate, validate_portfolio

SOLVER = Path("experiments/competitive_solver")
OUT = SOLVER / "runs/campaign_v3"
REF = SOLVER / "runs/campaign_v21"
S1 = Path("experiments/research_coordination/runs/cycle_43zo97pl")
PUZZLES = {"practice": Path("practice_puzzles.csv"), "scored": S1 / "scored_eligible_puzzles.csv"}


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_rows(path):
    with path.open(newline="", encoding="utf8") as file:
        return list(csv.DictReader(file))


def write_rows(path, columns, rows):
    with path.open("w", newline="", encoding="utf8") as file:
        writer = csv.DictWriter(file, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def dump(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n")


def prefer_candidate(current, candidate):
    return candidate if candidate is not None and len(candidate) < len(current) else current


def audit():
    start = time.process_time()
    sources = read_rows(Path("reports/public_frontier_128182/sources.csv"))
    excluded = {r["id"] for r in sources if "tkm2261" in r["source"]}
    selected = set(json.loads((S1 / "scored_ids.json").read_text())["selected_ids"])
    eligible = {r["id"] for r in read_rows(PUZZLES["scored"])}
    assert len(selected) == 100 and len(excluded) == 36 and len(eligible) == 97
    assert selected - excluded == eligible
    steps = sum(int(row["instructions"]) for row in sources)
    assert len(sources) == 1000 and steps == 128182
    manifest = json.loads((REF / "manifest.json").read_text())
    broken = [p for p, sha in manifest.items() if not Path(p).is_file() or digest(p) != sha]
    refs = {}
    for group, path in PUZZLES.items():
        refs[group] = validate_portfolio(path, REF / "portfolios" / (group + ".csv"))
        refs[group].pop("programs")
    assert (refs["practice"]["puzzle_count"], refs["practice"]["steps"]) == (200, 31323)
    assert (refs["scored"]["puzzle_count"], refs["scored"]["steps"]) == (97, 12372)
    result = {"historical_metadata_steps": steps, "eligible": sorted(eligible),
              "excluded_s1": sorted(selected & excluded), "v21_manifest_count": len(manifest),
              "v21_mismatches": broken, "v21_report_present": (REF/"report.md").is_file(),
              "input_sha256": {str(p): digest(p) for p in [REF/"manifest.json",REF/"report.md",REF/"summary.json",OUT/"protocol.md",*PUZZLES.values()]},
              "platform": platform.platform(), "cpu_affinity": len(os.sched_getaffinity(0)),
              "mem_total": Path("/proc/meminfo").read_text().splitlines()[0],
              "baseline":refs,"cpu_seconds":time.process_time()-start}
    dump(OUT/"validator/e0.json",result)
    return result


def consolidate():
    start = time.process_time()
    rewards = [json.loads(line) for line in (OUT/"benchmarks/winners.jsonl").read_text().splitlines()]
    cohort = set(json.loads((OUT/"construction/cohort.json").read_text()))
    if any(r["id"].startswith("scored_") and r["id"] not in cohort for r in rewards):
        raise ValueError("Unexpected scored ID outside the frozen pilot")
    for row in rewards:
        raw = json.dumps(row["program"], separators=(",", ":")).encode()
        if hashlib.sha256(raw).hexdigest() != row["candidate_hash"]:
            raise ValueError("Invalid candidate digest for " + row["id"])
    summary = {}
    for split, path in PUZZLES.items():
        rows = read_rows(path)
        puzzles = {r["id"]: Puzzle.from_dict(r) for r in rows}
        incumbents = {r["id"]: json.loads(r["program"]) for r in read_rows(REF/"portfolios"/f"{split}.csv")}
        baseline_candidates = read_rows(OUT/"construction"/f"{split}.csv")
        expected = cohort if split == "scored" else set(puzzles)
        if len(baseline_candidates) != len(expected) or {r["id"] for r in baseline_candidates} != expected:
            raise ValueError("E1 candidate portfolio lacks exact coverage for " + split)
        best = {}
        for row in baseline_candidates + [x for x in rewards if x["id"].startswith(split+"_")]:
            key = row["id"]
            program = row["program"]
            record = validate_candidate(puzzles[key], program)
            program = json.loads(program) if isinstance(program,str) else program
            assert len(program) == record["steps"]
            if key not in best or len(program) < len(best[key]):
                best[key] = program
        if not best:
            raise ValueError("No valid constructions: "+split)
        subset = OUT/"validator"/f"{split}_constructed_puzzles.csv"
        write_rows(subset,list(rows[0]),[r for r in rows if r["id"] in best])
        combined = {k:prefer_candidate(code,best.get(k)) for k,code in incumbents.items()}
        summary[split] = {}
        for name, programs, instances in [("competitive",combined,path),("independent",best,subset)]:
            target = OUT/"portfolios"/f"{split}_{name}.csv"
            write_rows(target,["id","program"],[{"id":k,"program":json.dumps(v,separators=(",",":"))} for k,v in sorted(programs.items())])
            report = validate_portfolio(instances,target)
            report.pop("programs")
            summary[split][name] = report
        summary[split]["improvements"] = {k:len(incumbents[k])-len(v) for k,v in combined.items() if len(v)<len(incumbents[k])}
        summary[split]["comparisons"] = {k:{"candidate":len(v),"incumbent":len(incumbents[k])} for k,v in sorted(best.items())}
    summary["cpu_seconds"] = time.process_time()-start
    dump(OUT/"validator/final.json",summary)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("stage",choices=["audit","consolidate"])
    if parser.parse_args().stage == "audit":
        audit()
    else:
        consolidate()

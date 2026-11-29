"""Compare shared checkpoints with the existing scaled-residual pass."""
import argparse
import csv
import hashlib
import json
import platform
import resource
import signal
from collections import Counter
from pathlib import Path
from time import process_time

from elf_calculator.constructors.elf_baselines import validate
from scripts.global_region_pilot import programs, puzzles
from scripts.shared_residual_search import optimize as residual_control
from scripts.validate_submission import verify

from shared_base import optimize_shared


def checksum(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, value):
    with path.open('x') as f:
        json.dump(value, f, indent=2)


def on_timeout(*_):
    raise TimeoutError('límite de CPU')


def evaluate(optimizer, p, incumbent, seconds):
    started = process_time()
    signal.setitimer(signal.ITIMER_PROF, seconds)
    try:
        proposed, diagnostics = optimizer(p, incumbent)
    except TimeoutError:
        proposed, diagnostics = incumbent, {"timeout": True}
    finally:
        signal.setitimer(signal.ITIMER_PROF, 0)
    try:
        validate(p, proposed)
    except ValueError as exc:
        proposed, diagnostics = incumbent, dict(diagnostics, error=str(exc))
    if len(proposed) >= len(incumbent):
        proposed = incumbent
    return proposed, dict(diagnostics, cpu_seconds=process_time() - started,
                          saved=len(incumbent) - len(proposed))


def run_kind(out, kind, dataset, seconds, trials, groups):
    started = process_time()
    for path, expected in dataset['sha256'].items():
        if checksum(path) != expected:
            raise ValueError(f'Entrada cambió: {path}')
    ps, base = puzzles(Path(dataset['puzzles'])), programs(Path(dataset['baseline']))
    ids = json.loads(Path(dataset['ids_file']).read_text())['selected_ids']
    if ids != dataset['ids'] or len(set(ids)) != len(ids) or not set(ids)<=ps.keys()&base.keys():
        raise ValueError(f'IDs inesperados: {kind}')
    if kind == 'scored' and (set(ps) != set(ids) or set(base) != set(ids)):
        raise ValueError('Se esperaba una cartera puntuable físicamente filtrada')

    def control(p, incumbent):
        code, moves = residual_control(p, incumbent, max_groups=groups)
        return code, dict(accepted_moves=len(moves))

    def shared(p, incumbent):
        return optimize_shared(p, incumbent, seconds=seconds * 0.9, max_trials=trials)

    output = dict(base)
    arms = {name:Counter() for name in ('control', 'shared')}
    wins = {}
    strata = {name:Counter() for name in ('large', 'other')}
    with (out/(kind+'_results.jsonl')).open('x') as f:
        for idx, pid in enumerate(ids):
            p, incumbent = ps[pid], base[pid]
            validate(p, incumbent)
            methods = [('control',control), ('shared',shared)]
            if idx % 2:
                methods.reverse()
            chosen = dict((name,evaluate(opt,p,incumbent,seconds)) for name,opt in methods)
            winner = min(('shared','control'),key=lambda name:len(chosen[name][0]))
            best = chosen[winner][0]
            output[pid] = best
            maximum = max(p.targets, default=0)
            stratum = strata['large' if maximum >= 10**15 else 'other']
            stratum['puzzles'] += 1
            stratum['saved'] += len(incumbent)-len(best)
            if len(best)<len(incumbent):
                wins[pid] = len(incumbent)-len(best)
            row = {}
            for name, (code, result) in chosen.items():
                row[name] = result
                arms[name]['cpu_seconds'] += result['cpu_seconds']
                arms[name]['improved'] += int(result['saved']>0)
                for k in ('saved','candidates','checkpoints','reachable_checkpoints',
                          'cyclic','intrinsic_cycle_filtered','lower_bound','compiled','expired','accepted_moves','timeout','error'):
                    arms[name][k] += int(bool(result[k])) if k=='error' and k in result else result.get(k,0)
            print(json.dumps(dict(id=pid, baseline=len(incumbent), final=len(best), maximum_target=maximum,
                                  winner=winner if pid in wins else 'original', arms=row)),file=f,flush=True)
    with (out/(kind+'.csv')).open('x',newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['id','program'])
        for pid, code in output.items():
            writer.writerow([pid,json.dumps(code,separators=(',',':'))])
    valid, total = verify(Path(dataset['puzzles']),out/(kind+'.csv'))
    assert valid == dataset['full_ids'] and total == dataset['full_baseline'] - sum(wins.values())
    return dict(evaluated=len(ids),saved=sum(wins.values()),improved=len(wins), candidates=arms['shared']['candidates'],
                by_puzzle=wins, arms={k:dict(v) for k,v in arms.items()},
                strata={k:dict(v) for k,v in strata.items()}, valid=valid,
                subset_before=dataset['subset_baseline'], subset_after=dataset['subset_baseline']-sum(wins.values()),
                full_final=total, cpu_seconds=process_time()-started,
                max_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                output_sha256=checksum(out/(kind+'.csv')))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest',type=Path)
    parser.add_argument('out',type=Path)
    parser.add_argument('--seconds',type=float,default=1)
    parser.add_argument('--trials',type=int,default=72)
    parser.add_argument('--groups',type=int,default=12)
    args = parser.parse_args()
    signal.signal(signal.SIGPROF,on_timeout)
    master = json.loads(args.manifest.read_text())
    deps = [Path(__file__),Path(__file__).with_name('shared_base.py'),
            Path('scripts/shared_residual_search.py'),
            Path('elf_calculator/optimizers/elf_schedule_select.py'),
            Path('elf_calculator/optimizers/elf_recipe_synthesis.py'),
            Path('elf_calculator/optimizers/elf_partial.py')]
    write_json(args.out/'manifest.json',dict(shared_manifest=str(args.manifest),
        sha256={str(p):checksum(p) for p in [args.manifest,*deps]}, parameters=dict(seconds=args.seconds,
        max_trials=args.trials,max_control_groups=args.groups,workers=1),
        python=platform.python_version(), technology='SIGPROF / ITIMER_PROF', random_seed=None))
    summary = {}
    for name, spec in master['datasets'].items():
        summary[name] = run_kind(args.out,name,spec,args.seconds,args.trials,args.groups)
        print(name,json.dumps(summary[name]),flush=True)
    write_json(args.out/'summary.json',summary)


if __name__ == '__main__':
    main()

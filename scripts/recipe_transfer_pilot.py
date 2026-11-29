"""Single-process, practice-only comparison of three single-root repair generators."""
import argparse
import csv
import gzip
import hashlib
import json
import platform
import resource
import sys
from collections import Counter, defaultdict
from itertools import combinations_with_replacement, product
from pathlib import Path
from tempfile import mkdtemp
from time import process_time

from elf_calculator.constructors.elf_baselines import Puzzle, validate
from scripts import experimental_recipe_transfer as exp
from scripts.compare_four import inverse
from scripts.validate_submission import verify

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'practice_puzzles.csv'
BASE = ROOT / 'reports/shared_factors_practice/portfolio.csv'
BANK = ROOT / 'reports/four_backward_practice'
ARMS = ('E0', 'E1', 'E2')
SALT = 'santa-r1-v1/'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def select(families):
    groups = defaultdict(list)
    for key, family in families.items():
        groups[family].append(key)
    return [k for family in sorted(groups)
            for k in sorted(groups[family], key=lambda i: digest((SALT+i).encode()))[:4]]


def programs(path):
    with path.open() as f:
        return {r['id']: json.loads(r['program']) for r in csv.DictReader(f)}


def stable_patch(patch):
    return tuple(sorted((v, op, min(a,b), max(a,b)) if op in ('+', '*')
                        else (v, op, a, b) for v, (op, a, b) in patch.items()))


def make_bank(puzzles, held_out):
    graphs = []
    started = process_time()
    for version in range(1, 5):
        for key, code in sorted(programs(BANK / f'E{version}.csv').items()):
            if key in held_out:
                continue
            p = puzzles[key]
            validate(p, code)
            graph = exp.recipes(p, code)
            live = exp.ordered(p.starting_values, p.targets, graph)
            graphs.append((f'{key}/E{version}', {v: graph[v] for v in live}))
    shared = process_time()-started
    started = process_time()
    shapes = {}
    truncated = 0
    for donor, graph in graphs:
        uses = Counter(a for _, x, y in graph.values() for a in {x, y})
        roots = sorted(graph, key=lambda v: (-uses[v], v))
        truncated += max(0, len(roots)-16)
        for root in roots[:16]:
            for t in exp.templates(graph, root):
                shapes.setdefault(t.signature, (donor, t))
    return graphs, list(shapes.values()), shared, process_time()-started, truncated


def context(p, base):
    graph = exp.recipes(p, base)
    initial = set(p.starting_values)
    live = exp.ordered(initial, p.targets, graph)
    uses = Counter(a for v in live for a in set(graph[v][1:]))
    cones = Counter(v for t in sorted(set(p.targets)) for v in exp.ordered(initial, [t], graph))
    anchors = initial | set(sorted(live, key=lambda v: (-cones[v], v))[:10])
    # Include both frequently reused values and expensive terminal branches.
    popular = sorted(live, key=lambda v: (-uses[v], v))
    exclusive = {v: sum(cones[a] == 1 for a in exp.ordered(initial, [v], graph)) for v in live}
    costly = sorted(live, key=lambda v: (-exclusive[v], v))
    roots = list(dict.fromkeys(v for pair in zip(popular, costly) for v in pair))[:16]
    return graph, roots, anchors, len(live)


def exact(roots, anchors, graphs, submit, counts, tick):
    for donor, graph in graphs:
        tick()
        for root in roots:
            if root not in graph:
                continue
            patch = exp._transfer(root, graph, {}, anchors)
            if patch is None or len(patch) > 6:
                counts['incompatible_input' if patch is None else 'over_six'] += 1
                continue
            submit(root, patch, donor_id=donor)


def parametrized(roots, anchors, shapes, limit, submit, reject, counts, tick):
    bank = defaultdict(list)
    for value, path in exp.adapters(anchors, limit):
        tick()
        if len(bank[value]) < 3:
            bank[value].append(path)
        else:
            counts['adapters_truncated'] += 1
    compatible = defaultdict(list)
    for donor, t in shapes:
        tick()
        if t.fixed <= anchors:
            compatible[len(t.nodes)].append((donor, t))
        else:
            counts['incompatible_input'] += 1
    chosen = []
    for size, entries in sorted(compatible.items()):
        # Uniform systematic sample in deterministic extraction order.
        n = min(32, len(entries))
        chosen.extend(entries[i*len(entries)//n] for i in range(n))
        counts['templates_truncated'] += len(entries)-n
    for donor, t in chosen:
        source = dict(donor_id=donor, template_id=t.signature, substituted_leaf=t.leaf)
        for root in roots:
            tick()
            try:
                required = t.required_input(root, limit)
            except ValueError as error:
                reject(root, str(error), source)
                continue
            if required is None:
                bindings = list(bank)[:64]
                counts['bindings_truncated'] += max(0, len(bank)-64)
            elif required not in bank:
                reject(root, 'no_adapter', source | {'binding': required})
                continue
            else:
                bindings = [required]
            for binding in bindings:
                info = source | {'binding': binding}
                try:
                    value, patch = t.evaluate(binding, limit)
                except ValueError as error:
                    reject(root, str(error), info)
                    continue
                if value != root:
                    reject(root, 'wrong_output', info)
                    continue
                for adapter in bank[binding]:
                    ops = [r[0] for r in adapter.values()]
                    submit(root, adapter | patch, **info, adapter_cost=len(ops),
                           adapter_type=''.join(ops) or 'identity')


def synthesis(roots, anchors, limit, submit, counts, tick):
    """Layered beam of arithmetic DAGs. Close a final edge by inverse lookup."""
    goals = set(roots)
    if not goals:
        return
    beam = [{}]
    for depth in range(1, 6):
        options = {}
        for path in beam:
            available = anchors | path.keys()
            if path:
                newest = next(reversed(path))
                pairs = ((newest, a) for a in sorted(available))
            else:
                pairs = combinations_with_replacement(sorted(available), 2)
            predecessors = defaultdict(list)
            for root in roots:
                for a in sorted(available):
                    for op, b, reverse in inverse(root, a):
                        if 0 < b <= limit and root not in (a, b):
                            predecessors[b].append((root, (op,b,a) if reverse else (op,a,b)))
            for a, b in pairs:
                tick()
                for v, rule in exp._operations(a, b, limit):
                    if v in rule[1:]:
                        continue
                    patch = path | {v: rule}
                    if v in goals and v not in path:
                        submit(v, patch)
                    if v in available:
                        continue
                    for root, final in predecessors.get(v, ()):
                        if root not in path:
                            submit(root, patch | {root: final})
                    # Include doubled/squared last result as a shared operand.
                    for root, final in exp._operations(v, v, limit):
                        if root in goals and root != v and root not in path:
                            submit(root, patch | {root: final})
                    if depth < 5:
                        score = min(abs(root-v) for root in goals)
                        options.setdefault(stable_patch(patch), (score, patch))
        keys = sorted(options, key=lambda k: (options[k][0], k))
        counts['beam_truncated'] += max(0, len(keys)-32)
        beam = [options[k][1] for k in keys[:32]]
        if not beam:
            break


class BudgetExpired(Exception):
    pass


def run_arm(p, base, arm, graphs, shapes, seconds, prep, emit, run_id,
            compiler_mode='C0', candidate_sink=None):
    started = process_time()
    def elapsed():
        return prep + process_time()-started

    def tick():
        if elapsed() >= seconds:
            raise BudgetExpired

    own, roots, anchors, nodes = context(p, base)
    initial = set(p.starting_values)
    best = base
    seen = set()
    counts = Counter(roots_discarded=nodes-len(roots))
    reasons = Counter()
    compile_cpu = 0.0
    replay_cpu = 0.0
    first = None
    checkpoints = {s: len(base) for s in (1, 3, 10)}
    status = 'completed'
    header = dict(run_id=run_id, puzzle_id=p.id, arm=arm, compiler_mode=compiler_mode,
                  anchor_id=sorted(anchors),
                  donor_id=None, template_id=None, substituted_leaf=None, adapter_type=None,
                  adapter_cost=None, candidate_signature=None, baseline_dag_nodes=nodes,
                  candidate_dag_nodes=None, baseline_instructions=len(base),
                  candidate_instructions=None, cycle_detected=None, arithmetic_valid=None,
                  allocation_valid=None, replay_valid=None, net_savings=None, delta_dag=None,
                  recomputations=None, peak_live_registers=None)

    def record(root, reason, fields):
        event = header | fields
        if event['candidate_signature'] is None and event['template_id'] is not None:
            identity = (root, event['template_id'], event.get('binding'))
            event['candidate_signature'] = digest(repr(identity).encode())
        if reason in ('inexact_division', 'out_of_range'):
            event['arithmetic_valid'] = False
        emit(event | dict(root=root, cpu_time=elapsed(), rejection_reason=reason))
        reasons[reason or 'accepted'] += 1

    def reject(root, reason, fields):
        tick()
        record(root, reason, fields)

    def submit(root, patch, **info):
        nonlocal best, first, compile_cpu, replay_cpu
        optional = sorted((own.keys() & patch.keys()) - {root})
        for choices in product((False, True), repeat=len(optional)):
            tick()
            omit = {v for v, keep in zip(optional, choices) if keep}
            change = {v:r for v,r in patch.items() if v not in omit and v not in initial
                      and own.get(v) != r}
            key = stable_patch(change)
            if not key or key in seen:
                counts['duplicates_or_unchanged'] += 1
                continue
            seen.add(key)
            signature = digest(repr(key).encode())
            if candidate_sink is not None:
                candidate_sink(p.id, arm, signature, root, change, info, sorted(anchors))
            code, result = exp._evaluate_patch(p, base, change, initial, own, nodes,
                                               diagnostics=True, compiler_mode=compiler_mode)
            compile_cpu += result.get('cpu_compilation') or 0.0
            replay_cpu += result.get('cpu_replay_validation') or 0.0
            reason = result['reason']
            size = result['candidate_nodes']
            if reason == 'no_structural_reduction' and info.get('adapter_cost'):
                free = exp.ordered(initial | {info['binding']}, p.targets, own | change)
                if len(free) < len(base):
                    reason = 'adapter_too_costly'
            fields = dict(candidate_signature=signature, candidate_dag_nodes=size,
                          candidate_instructions=result['instructions_after'],
                          cycle_detected=(reason == 'cycle') if reason != 'missing_dependency' else None,
                          arithmetic_valid=True if size is not None and reason not in
                          ('wrong_value','inexact_division','out_of_range') else None,
                          replay_valid=result['program_valid'], allocation_valid=result['allocation_valid'],
                          delta_dag=nodes-size if size is not None else None,
                          peak_live_registers=result.get('peak_live_registers'),
                          recomputations=result.get('recomputations'), net_savings=result['net_savings'])
            if fields['delta_dag'] is not None and fields['delta_dag'] > 0:
                counts['dag_reductions'] += 1
            if fields['replay_valid']:
                counts['replay_valid'] += 1
                counts['recomputations'] += fields['recomputations']
                counts['peak_live_registers'] = max(counts['peak_live_registers'],
                                                     fields['peak_live_registers'])
            if info.get('adapter_cost') is not None:
                counts['adapter_cost_sum'] += info['adapter_cost']
                counts['adapted_patches'] += 1
            when = elapsed()
            if when >= seconds:
                record(root, 'budget_exhausted', info | fields)
                raise BudgetExpired
            if code is not None and len(code) < len(best):
                best = code
                if first is None:
                    first = when
                for s in checkpoints:
                    if when <= s:
                        checkpoints[s] = len(best)
            record(root, None if reason == 'accepted' else reason, info | fields)

    try:
        tick()
        if arm == 'E0':
            exact(roots, anchors, graphs, submit, counts, tick)
        elif arm == 'E1':
            parametrized(roots, anchors, shapes, p.value_limit, submit, reject, counts, tick)
        elif arm == 'E2':
            synthesis(roots, anchors, p.value_limit, submit, counts, tick)
        else:
            raise ValueError(arm)
    except BudgetExpired:
        status = 'budget_exhausted'
        if not reasons[status]:
            record(None, status, {})
    total_cpu = elapsed()
    return best, dict(puzzle_id=p.id, arm=arm, compiler_mode=compiler_mode,
                      baseline_instructions=len(base),
                      final=len(best), saved=len(base)-len(best), cpu=total_cpu, prep=prep,
                      cpu_compilation=compile_cpu, cpu_replay_validation=replay_cpu,
                      cpu_generation=max(0.0,total_cpu-prep-compile_cpu-replay_cpu),
                      first=first, status=status, at_1=checkpoints[1], at_3=checkpoints[3],
                      at_10=checkpoints[10], events=sum(reasons.values()), unique=len(seen),
                      roots=roots, anchors=sorted(anchors), reasons=dict(reasons), counters=dict(counts),
                      process_peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)


def summarize(rows):
    totals = {}
    by_id = defaultdict(dict)
    for r in rows:
        by_id[r['puzzle_id']][r['arm']] = r['saved']
    for a in ARMS:
        selected = [r for r in rows if r['arm'] == a]
        gain = sum(r['saved'] for r in selected)
        cpu = sum(r['cpu'] for r in selected)
        totals[a] = dict(saved=gain, cpu=cpu, rate=60*gain/cpu if cpu else 0,
                         wins=sum(r['saved'] > 0 for r in selected),
                         stops=dict(Counter(r['status'] for r in selected)))
    exclusive = sum(max(0, g['E1']-max(g['E0'],g['E2'])) for g in by_id.values())
    wins = sum(g['E1'] > g['E0'] for g in by_id.values())
    advance = (wins >= 2 and exclusive > 0 and totals['E1']['rate'] >= totals['E2']['rate']
               and all(r['status'] != 'error' for r in rows))
    return dict(arms=totals, exclusive_E1=exclusive, E1_beats_E0=wins, advance=advance,
                E1_minus_E0=totals['E1']['saved']-totals['E0']['saved'],
                E1_minus_E2=totals['E1']['saved']-totals['E2']['saved'])


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False)+'\n')


def export_verified(path, base, replacements):
    with path.open('x', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(('id','program'))
        for k, original in base.items():
            writer.writerow((k, json.dumps(replacements.get(k, original), separators=(',',':'))))
    count, total = verify(DATA, path)
    expected = sum(len(replacements.get(k, original)) for k, original in base.items())
    if (count, total) != (200, expected):
        raise ValueError('Error al verificar la cartera exportada')
    return total


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seconds', type=float, default=10)
    args = parser.parse_args()
    if args.seconds <= 0:
        parser.error('seconds must be positive')
    _, hard = resource.getrlimit(resource.RLIMIT_AS)
    soft, _ = resource.getrlimit(resource.RLIMIT_AS)
    cap = min(x for x in (soft, hard, 1 << 30) if x != resource.RLIM_INFINITY)
    resource.setrlimit(resource.RLIMIT_AS, (cap, hard))
    parent = ROOT/'reports/parameterized_recipes/runs'
    parent.mkdir(parents=True, exist_ok=True)
    out = Path(mkdtemp(prefix='pilot_', dir=parent))
    print(out, flush=True)
    if verify(DATA, BASE) != (200, 31830):
        raise ValueError('Baseline inesperado')
    base = programs(BASE)
    with DATA.open() as f:
        raw = list(csv.DictReader(f))
    puzzles = {r['id']: Puzzle.from_dict(r) for r in raw}
    families = {r['id']:r['family'] for r in raw}
    ids = select(families)
    if len(ids) != 20 or len(set(base)-set(ids)) != 180:
        raise ValueError('Muestra inesperada')
    inputs = [DATA, BASE, *(BANK/f'E{i}.csv' for i in range(1,5)),
              Path(__file__), Path(exp.__file__), ROOT/'scripts/cross_puzzle_segments.py',
              ROOT/'elf_calculator/optimizers/elf_partial.py', ROOT/'scripts/tail_cross.py',
              ROOT/'elf_calculator/constructors/elf_baselines.py', ROOT/'scripts/validate_submission.py']
    manifest = dict(run_id=out.name, pilot=ids, donor_ids=sorted(set(puzzles)-set(ids)),
                    families={k:families[k] for k in ids}, order_salt=SALT,
                    randomness='none', seconds=args.seconds, python=sys.version,
                    platform=platform.platform(), address_limit=cap, baseline=31830,
                    sha256={str(f.resolve().relative_to(ROOT)):digest(f.read_bytes()) for f in inputs},
                    criteria='E1 beats E0 on >=2 IDs, both on >=1, rate >= E2; all exports verified',
                    limits=dict(roots=16, extra_anchors=10, operations=6, donor_roots=16,
                                templates_per_size=32, adapters_per_value=3, nonlinear_bindings=64,
                                beam=32))
    write_json(out/'manifest.json', manifest)
    graphs, shapes, shared, extra, cut = make_bank(puzzles, set(ids))
    prep = dict(E0=shared, E1=shared+extra, E2=0)
    write_json(out/'bank.json', dict(graphs=len(graphs), templates=len(shapes),
                                     charged_cpu=prep, donor_roots_truncated_E1=cut))
    rows = []
    replacements = {a:{} for a in ARMS}
    with gzip.open(out/'events.jsonl.gz', 'wt', compresslevel=1) as f:
        def emit(event):
            f.write(json.dumps(event, separators=(',',':'))+'\n')
        for n,k in enumerate(ids):
            order = ARMS[n%3:] + ARMS[:n%3]
            for arm in order:
                started = process_time()
                try:
                    code, row = run_arm(puzzles[k], base[k], arm, graphs, shapes, args.seconds,
                                        prep[arm]/len(ids), emit, out.name)
                    validate(puzzles[k], code)
                    replacements[arm][k] = code
                except Exception as exc:
                    row = dict(puzzle_id=k, arm=arm, saved=0, final=len(base[k]),
                               baseline_instructions=len(base[k]), status='error',
                               cpu=process_time()-started+prep[arm]/len(ids), error=repr(exc))
                rows.append(row)
                print(k, arm, row['status'], row['saved'], round(row['cpu'], 3), flush=True)
            f.flush()
    with (out/'results.csv').open('x', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(dict.fromkeys(key for r in rows for key in r)))
        writer.writeheader()
        for r in rows:
            writer.writerow({k:json.dumps(v) if isinstance(v,(dict,list)) else v for k,v in r.items()})
    best = {k:min([base[k]]+[v.get(k,base[k]) for v in replacements.values()], key=len) for k in ids}
    totals = {a:export_verified(out/f'{a}.csv',base,rep) for a,rep in replacements.items()}
    totals['combined'] = export_verified(out/'portfolio.csv',base,best)
    summary = summarize(rows) | dict(verified_portfolios=totals)
    write_json(out/'summary.json', summary)
    lines = ['# Piloto de transferencia de recetas', '',
             '| Brazo | Ahorro | IDs mejorados | CPU (s) | Pasos/min | Total verificado (200) |',
             '|---|---:|---:|---:|---:|---:|']
    for a,m in summary['arms'].items():
        lines.append(f"| {a} | {m['saved']} | {m['wins']} | {m['cpu']:.3f} | {m['rate']:.3f} | {totals[a]} |")
    lines += ['', f"Contribución exclusiva de E1: {summary['exclusive_E1']}.",
              f"Cartera combinada: {totals['combined']} pasos, 200 IDs reproducidos.",
              f"Criterio para ampliar: {summary['advance']}.", '',
              'El detalle apareado, los puntos de lectura y las razones por brazo están en results.csv.']
    (out/'report.md').write_text('\n'.join(lines)+'\n')


if __name__ == '__main__':
    main()

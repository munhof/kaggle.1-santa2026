"""Piloto F1 sobre los certificados históricos de R2. Ejecutar con python -m."""
import argparse
import csv
import json
import platform
from collections import Counter, defaultdict
from pathlib import Path
from tempfile import mkdtemp
from time import process_time

from scripts.context_synthesis import boundary, bfs_result, compile_repair, rank_values
from scripts.global_region_pilot import (DATA, PRACTICE, ROOT, digest, export_verified,
                                        packed, programs, puzzles, regions, signature, verify, write)
from elf_calculator.optimizers.elf_a4 import _state

R2 = ROOT/'reports/global_regions_kc68m1o3/pilot_a9setgrd/R2'
PARENT = ROOT/'experiments/f1_contextual_synthesis/runs'
MODES = ('Random', 'Guided')


def jsonl(out, name, rows):
    with (out/(name+'.jsonl')).open('x') as f:
        for row in rows:
            print(packed(row), file=f)


def checksums(paths):
    return {str(p.relative_to(ROOT)): digest(p.read_bytes()) for p in paths}


def remaining_slot(per_candidate, elapsed, per_region):
    return min(per_candidate, max(0, per_region-elapsed))


def recover(manifest, ps, base):
    wanted = defaultdict(list)
    for line, raw in enumerate((R2/'events.jsonl').read_bytes().splitlines(), 1):
        e = json.loads(raw)
        if e['mode'] != 'bfs':
            continue
        if not (e['proven'] and e['status'] == 'original_optimal' and e['path'] is None
                and e['best_cost'] == e['original_cost'] == e['lower_bound']
                and e['region'] == signature([e['puzzle'], e['nodes']]) == e['synthetic_puzzle_id']):
            raise ValueError(f'Certificado R2 inconsistente en línea {line}')
        wanted[e['region']].append((line, digest(raw), e))
    cuts, unresolved = {}, []
    for pid in manifest['sample']:
        p, code = ps[pid], base[pid]
        for r in regions(p, code, **dict(minimum=manifest['parameters']['min_ops'],
                                         maximum=manifest['parameters']['max_ops'],
                                         max_inputs=manifest['parameters']['max_inputs'],
                                         max_outputs=manifest['parameters']['max_outputs'])):
            rid = signature([pid, r['nodes']])
            if rid not in wanted:
                continue
            cert = []
            for line, h, e in wanted.pop(rid):
                if (tuple(e['inputs']), tuple(e['outputs']), e['original_cost']) != (
                        r['inputs'], r['outputs'], len(r['ops'])):
                    unresolved.append(dict(region=rid, reason='contrato distinto', line=line))
                    break
                cert.append(dict(line=line, sha256=h, policy=e['policy'], lower_bound=e['lower_bound'],
                                 expanded=e['expanded'], status=e['status']))
            else:
                cuts[rid] = dict(r, region=rid, puzzle=pid, source_program_hash=signature(code),
                                 bfs_certificate=cert, region_cost=len(r['ops']))
    unresolved.extend(dict(region=rid, reason='sin región en el programa', line=v[0][0])
                      for rid, v in wanted.items())
    return cuts, unresolved


def run(opt):
    begin = process_time()
    archive = json.loads((R2/'manifest.json').read_text())
    sources = [DATA, PRACTICE, R2/'events.jsonl', R2/'manifest.json', R2/'verification.json',
               Path(__file__).resolve(), ROOT/'scripts/context_synthesis.py', ROOT/'scripts/f1_contextual_report.py',
               ROOT/'scripts/global_regions.py', ROOT/'scripts/global_region_benchmark.py',
               ROOT/'scripts/global_region_pilot.py', ROOT/'scripts/experimental_recipe_transfer.py',
               ROOT/'scripts/dag_scheduling_experiment.py', ROOT/'scripts/validate_submission.py',
               ROOT/'elf_calculator/optimizers/elf_schedule_select.py',
               ROOT/'elf_calculator/optimizers/elf_a4.py', ROOT/'elf_calculator/optimizers/elf_partial.py',
               ROOT/'elf_calculator/constructors/elf_baselines.py']
    hashes = checksums(sources)
    for key, expected in archive['sha256'].items():
        if key in hashes and hashes[key] != expected:
            raise ValueError(f'Entrada histórica distinta: {key}')
    if hashes['scripts/global_region_benchmark.py'] != archive['runner_hash']:
        raise ValueError('Versión de R2 distinta')
    if verify(DATA, PRACTICE) != (200, 31656):
        raise ValueError('Cartera inesperada')
    PARENT.mkdir(exist_ok=True, parents=True)
    out = Path(mkdtemp(prefix='physical_', dir=PARENT))
    print(out, flush=True)
    ids = archive['sample']
    manifest = dict(source=str(R2.relative_to(ROOT)), sample=ids, parameters=vars(opt),
                    sha256=hashes, python=platform.python_version(), baseline=31656,
                    max_bfs_cpu_per_region=opt.seconds*opt.values,
                    max_expansions_per_region=opt.cap*opt.values,
                    physical_boundary='hoist to first selected instruction; no extra emissions',
                    choice='one best replacement per receiver and arm; direct witness wins scheduling ties',
                    phases=['recover','frontier','Random','Guided','compile','replay'])
    write(out/'manifest.json', manifest)
    ps, base = puzzles(DATA), programs(PRACTICE)
    cuts, unresolved = recover(archive, ps, base)
    jsonl(out, 'regions', cuts.values())
    events = list(unresolved)
    traces, covered = {}, {}
    for pid in ids:
        p, code = ps[pid], base[pid]
        states = _state(p, code)
        goals = set(p.targets)
        hit = goals.intersection(p.starting_values)
        coverage = [sorted(hit)]
        for i, (_, _, _, d) in enumerate(code):
            if states[i+1][d] in goals:
                hit.add(states[i+1][d])
            coverage.append(sorted(hit))
        traces[pid], covered[pid] = states, coverage
    boundaries, external_rows = {}, []
    for rid, r in cuts.items():
        pid = r['puzzle']
        first = r['nodes'][0]
        context = dict(region=rid, puzzle=pid, index=first, registers=traces[pid][first],
                       covered=covered[pid][first], contiguous=r['nodes'][-1]-first+1 == len(r['nodes']))
        try:
            ext, tail = boundary(ps[pid], base[pid], r, traces[pid])
            boundaries[rid] = (ext, tail)
            external_rows.append(dict(context, physical=True, external=ext))
        except ValueError as exc:
            external_rows.append(dict(context, physical=False, reason=str(exc)))
            events.append(dict(region=rid, stage='frontier', reason=str(exc)))
    jsonl(out, 'external_values', external_rows)
    contracts, results, slots = [], [], []
    improved = {}
    ranking_cpu = Counter()
    region_budget = opt.values * opt.seconds
    for mode in MODES:
        for rid, (ext, _) in boundaries.items():
            r = cuts[rid]
            pid = r['puzzle']
            start = process_time()
            ranked = rank_values(r, ext, ps[pid].value_limit, mode, rid, opt.seed)
            ranking_cpu[mode] += process_time()-start
            for rank, c in enumerate(ranked[:opt.values], 1):
                uid = signature([rid,c])
                context = dict(contract=uid, region=rid, puzzle=pid, mode=mode, c=c,
                               original=len(r['ops']), rank=rank)
                contracts.append(dict(context, inputs=sorted((*r['inputs'],c)), outputs=r['outputs'],
                                      registers=ext[c], value_limit=ps[pid].value_limit))
                allowance = remaining_slot(opt.seconds, process_time()-start, region_budget)
                try:
                    sol = bfs_result(ps[pid], r, c, opt.cap, allowance)
                except ValueError as exc:
                    sol = dict(status='INVALID', path=None, proven=False, expanded=0, cpu=0,
                               error=str(exc))
                results.append(dict(context, cpu_allowance=allowance, **sol))
                if sol['status'] == 'IMPROVED':
                    improved.setdefault(uid, (rid,c,sol['path']))
            slots.append(dict(region=rid, mode=mode, candidates=min(len(ext),opt.values),
                              region_cpu=process_time()-start, budget=region_budget))
    jsonl(out, 'region_budgets', slots)
    jsonl(out, 'contracts', contracts)
    jsonl(out, 'bfs_results', results)
    print('F1 BFS',Counter(x['status'] for x in results), flush=True)
    compilation = {}
    for uid, (rid,c,path) in improved.items():
        r = cuts[rid]
        pid = r['puzzle']
        code = base[pid]
        start = process_time()
        best, stats = compile_repair(ps[pid],code,r,c,path,boundaries[rid][1])
        row = dict(contract=uid, region=rid, puzzle=pid, c=c, original_local=len(r['ops']),
                   best_local=len(path), baseline=len(code), final=len(best), saved=len(code)-len(best),
                   cpu=process_time()-start, program_hash=signature(best), **stats)
        compilation[uid] = (row,best)
        events.append(dict(stage='compile', **row))
    with (out/'compilation_results.csv').open('x', newline='') as f:
        fields = ['contract','region','puzzle','c','original_local','best_local','baseline','final',
                  'saved','direct','S0','S1','S3','winner','graph_nodes','recomputations','cpu',
                  'program_hash','errors','error']
        w = csv.DictWriter(f,fieldnames=fields,extrasaction='ignore')
        w.writeheader()
        for row,_ in compilation.values():
            w.writerow(dict(row,**{s:row['lengths'].get(s) for s in ('direct','S0','S1','S3')},
                            recomputations=packed(row.get('recomputations')), errors=packed(row.get('errors'))))
    jsonl(out,'events',events)
    summary = dict(recovered=len(cuts), missing=unresolved, physical=len(boundaries),
                   noncontiguous=sum(not r['contiguous'] for r in external_rows),
                   noncontiguous_proved=sum(not r['contiguous'] and r['physical'] for r in external_rows),
                   with_external=sum(bool(e) for e,_ in boundaries.values()),
                   external_occurrences=sum(len(e) for e,_ in boundaries.values()),
                   contracts_unique=len({x['contract'] for x in contracts}),
                   improved_unique=len(improved), improved_regions=len({r for r,c,path in improved.values()}),
                   converted_unique=sum(row['saved']>0 for row,_ in compilation.values()),
                   compile_cpu=sum(row['cpu'] for row,_ in compilation.values()),
                   valid_schedules=sum(len(set(row['lengths'])&{'S0','S1','S3'}) for row,_ in compilation.values()),
                   ranking_cpu=dict(ranking_cpu), arms={}, by_size={}, per_puzzle=[])
    bests = {name:{} for name in (*MODES,'combined')}
    for mode in MODES:
        rows = [x for x in results if x['mode']==mode]
        accepted = []
        for x in rows:
            if x['contract'] not in compilation:
                continue
            row, program = compilation[x['contract']]
            if row['saved'] > 0:
                accepted.append(row)
                for group in (mode, 'combined'):
                    pid=x['puzzle']
                    if len(program)<len(bests[group].get(pid,base[pid])):
                        bests[group][pid]=program
        summary['arms'][mode]=dict(contracts=len(rows), outcomes=dict(Counter(x['status'] for x in rows)),
                                  expanded=sum(x['expanded'] for x in rows), bfs_cpu=sum(x['cpu'] for x in rows),
                                  converted=len(accepted), compilation_cpu_standalone=sum(
                                      compilation[x['contract']][0]['cpu'] for x in rows if x['contract'] in compilation))
    for k,a,b in [('3',3,3),('4–5',4,5),('6–8',6,8)]:
        summary['by_size'][k]=dict(regions=sum(a<=len(r['ops'])<=b for r in cuts.values()))
        for mode in MODES:
            rows=[x for x in results if x['mode']==mode and a<=x['original']<=b]
            summary['by_size'][k][mode]=dict(Counter(x['status'] for x in rows))
    for group,changes in bests.items():
        path=out/(group+'.csv')
        total=export_verified(path,base,changes)
        summary['arms'].setdefault(group,{}).update(total=total,saved=31656-total, improved=len(changes),
                                                    replay_ids=200,sha256=digest(path.read_bytes()))
    for pid in ids:
        summary['per_puzzle'].append(dict(puzzle=pid, original=len(base[pid]),
                                          **{k:len(v.get(pid,base[pid])) for k,v in bests.items()}))
    summary['cpu_total']=process_time()-begin
    summary['top_values']=[dict(puzzle=row['puzzle'],region=row['region'],c=row['c'],
                                local_saved=row['original_local']-row['best_local'],physical_saved=row['saved'])
                           for row,_ in sorted(compilation.values(),key=lambda t: (
                               t[0]['original_local']-t[0]['best_local'],t[0]['saved']),reverse=True)[:10]]
    summary['raw_with_external'] = sum(bool(set(x['registers']) - {None} -
                                               set(cuts[x['region']]['inputs'])) for x in external_rows)
    unique = {x['contract']:x for x in contracts}
    summary['tight_output_bound'] = sum(len(set(x['outputs'])-set(x['inputs'])) == x['original']
                                        for x in unique.values())
    summary['external_already_output'] = sum(x['c'] in x['outputs'] for x in unique.values())
    for mode in MODES:
        arm_slots = [x['region_cpu'] for x in slots if x['mode'] == mode]
        summary['arms'][mode].update(search_phase_cpu=sum(arm_slots), max_region_cpu=max(arm_slots,default=0))
    write(out/'summary.json',summary)
    from scripts.f1_contextual_report import report
    report(out)
    print(json.dumps(summary['arms']), flush=True)
    return out


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--values',type=int,default=5)
    parser.add_argument('--seconds',type=float,default=0.055)
    parser.add_argument('--cap',type=int,default=500)
    parser.add_argument('--seed',type=int,default=26)
    args=parser.parse_args()
    if min(args.values,args.seconds,args.cap)<=0:
        parser.error('Los presupuestos deben ser positivos')
    run(args)

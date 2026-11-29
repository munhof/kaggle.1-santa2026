"""Frozen-candidate and end-to-end reassessment of recipe transfer.

This research runner is isolated from the production pipeline.  The first stage
replays the two archived practice_0005 DAGs; optional pilot mode is implemented
by ``recipe_transfer_pilot`` with an explicit compiler mode.
"""
import csv
import gzip
import hashlib
import json
import argparse
import platform
import gzip
from pathlib import Path
from tempfile import mkdtemp
from time import process_time

from elf_calculator.constructors.elf_baselines import validate
from scripts.dag_scheduling_experiment import plan

ROOT = Path(__file__).resolve().parents[1]
PILOT = ROOT/'reports/parameterized_recipes/runs/pilot_sj750l7s'


def candidate_graph_hash(graph):
    """Hash an exact producer map; operand order is retained for reproducibility."""
    payload = json.dumps({str(k): list(v) for k, v in sorted(graph.items())},
                         sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(payload.encode()).hexdigest()


def compile_candidate(puzzle, original, graph):
    """Compile one frozen DAG with C0 and C1, retaining original as fallback."""
    validate(puzzle, original)
    candidate_graph_hash(graph)  # Ensure the frozen object is serializable and stable.
    timings = {}
    codes = {'original': original}
    errors = {}
    for strategy in ('S0', 'S1', 'S3'):
        started = process_time()
        try:
            code, _ = plan(strategy, puzzle, graph, original)
            validate(puzzle, code)
            codes[strategy] = code
        except (ValueError, TypeError, KeyError, IndexError, RecursionError) as exc:
            errors[strategy] = repr(exc)
        timings[strategy] = process_time()-started
    s0 = codes.get('S0')
    compiled = [name for name in ('S0', 'S1', 'S3') if name in codes]
    c1_strategy = min(compiled, key=lambda name: len(codes[name])) if compiled else None
    c0_selected = min(('original', 'S0'), key=lambda name: len(codes.get(name, original)))
    selected = min(('original', *compiled), key=lambda name: len(codes[name]))
    return dict(candidate_id=candidate_graph_hash(graph), dag_hash=candidate_graph_hash(graph),
                dag_nodes=len(graph), baseline_instructions=len(original),
                s0_instructions=len(s0) if s0 is not None else None,
                s1_instructions=len(codes['S1']) if 'S1' in codes else None,
                s3_instructions=len(codes['S3']) if 'S3' in codes else None,
                c0_instructions=len(s0) if s0 is not None else None,
                c0_selected_instructions=len(codes[c0_selected]), c0_winner=c0_selected,
                c1_instructions=len(codes[c1_strategy]) if c1_strategy else None,
                c1_winner=c1_strategy, c1_selected_instructions=len(codes[selected]),
                selected=codes[selected], winner=selected,
                compiler_savings=(len(s0)-len(codes[c1_strategy]))
                if s0 is not None and c1_strategy is not None else None,
                c0_code=codes.get('S0'), c1_code=codes.get(c1_strategy) if c1_strategy else None,
                cpu_s0=timings.get('S0'), cpu_multistrategy=sum(timings.values()),
                strategy_cpu=timings, errors=errors,
                status='valid' if compiled else 'fallback')


def load_archived_candidates():
    """Load the two known E1 cuts by matching their signatures against archived events."""
    from scripts.dag_scheduling_experiment import load_cases
    puzzle, original, input_hash, cases = load_cases()
    with PILOT.joinpath('manifest.json').open() as f:
        manifest = json.load(f)
    return puzzle, original, input_hash, manifest, cases


def write_frozen_candidates(path, puzzle, original, baseline_hash, manifest, cases):
    metadata = {}
    with gzip.open(PILOT/'events.jsonl.gz', 'rt', encoding='utf-8') as events:
        for line in events:
            row = json.loads(line)
            if row['puzzle_id'] == puzzle.id and row['arm'] == 'E1' and (row.get('delta_dag') or 0) > 0:
                metadata[row['candidate_signature']] = row
    with path.open('x', encoding='utf-8') as f:
        for candidate_id, graph in sorted(cases.items()):
            source = metadata[candidate_id]
            row = dict(puzzle_id=puzzle.id, arm=source['arm'], candidate_id=candidate_id,
                       candidate_signature=source['candidate_signature'],
                       receiver_root=source['root'], anchor_signature=hashlib.sha256(
                           json.dumps(source['anchor_id'], separators=(',', ':')).encode()).hexdigest(),
                       anchors=source['anchor_id'], donor_id=source['donor_id'],
                       template_id=source['template_id'],
                       substituted_leaf=source['substituted_leaf'], adapter_type=source['adapter_type'],
                       adapter_cost=source['adapter_cost'], dag_hash=candidate_graph_hash(graph),
                       baseline_program_hash=baseline_hash, dag=graph)
            f.write(json.dumps(row, sort_keys=True, separators=(',', ':'))+'\n')


def read_portfolio(path):
    with path.open(newline='', encoding='utf-8') as f:
        return {row['id']: json.loads(row['program']) for row in csv.DictReader(f)}


def run_end_to_end(out, seconds=10):
    from collections import Counter, defaultdict
    from scripts import recipe_transfer_pilot as pilot
    from scripts.validate_submission import verify

    data = ROOT/'practice_puzzles.csv'
    baseline_path = ROOT/'reports/practice_multi_schedule_5l2e52fb/portfolio_combined.csv'
    if verify(data, baseline_path) != (200, 31656):
        raise ValueError('The frozen current baseline is not the verified 31,656-step portfolio')
    base = read_portfolio(baseline_path)
    with data.open(newline='', encoding='utf-8') as f:
        raw = list(csv.DictReader(f))
    puzzles = {r['id']: pilot.Puzzle.from_dict(r) for r in raw}
    old_manifest = json.loads((PILOT/'manifest.json').read_text())
    ids = old_manifest['pilot']
    if len(ids) != 20 or any(k not in base for k in ids):
        raise ValueError('Archived 20-puzzle sample does not match the current practice baseline')

    graphs, shapes, graph_cpu, template_cpu, roots_truncated = pilot.make_bank(puzzles, set(ids))
    prep = dict(E0=graph_cpu, E1=graph_cpu+template_cpu, E2=0.0)
    configs = [(arm, mode) for arm in pilot.ARMS for mode in ('C0', 'C1')]
    replacements = {f'{a}-{c}': {} for a,c in configs}
    rows = []
    with gzip.open(out/'events.jsonl.gz', 'wt', encoding='utf-8', compresslevel=1) as events:
        for index, pid in enumerate(ids):
            rotation = index % len(configs)
            order = configs[rotation:]+configs[:rotation]
            for arm, compiler in order:
                label = f'{arm}-{compiler}'
                started = process_time()
                try:
                    program, result = pilot.run_arm(
                        puzzles[pid], base[pid], arm, graphs, shapes, seconds,
                        prep[arm]/len(ids),
                        lambda e: events.write(json.dumps(e, separators=(',', ':'))+'\n'),
                        out.name, compiler_mode=compiler)
                    validate(puzzles[pid], program)
                    replacements[label][pid] = program
                except Exception as exc:
                    result = dict(puzzle_id=pid, arm=arm, compiler_mode=compiler,
                                  baseline_instructions=len(base[pid]), final=len(base[pid]),
                                  saved=0, cpu=process_time()-started, status='error', error=repr(exc),
                                  cpu_compilation=None, cpu_generation=None,
                                  cpu_replay_validation=None)
                    replacements[label][pid] = base[pid]
                result['config'] = label
                rows.append(result)
                events.flush()

    with (out/'end_to_end_results.csv').open('x', newline='', encoding='utf-8') as f:
        fields = list(dict.fromkeys(k for row in rows for k in row))
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: json.dumps(v, sort_keys=True) if isinstance(v,(dict,list)) else v
                             for k,v in row.items()})

    portfolios = {}
    for config, repl in replacements.items():
        portfolio_path = out/(config.replace('-', '_')+'.csv')
        total = pilot.export_verified(portfolio_path, base, repl)
        portfolios[config] = total
    combined = {}
    for pid, original in base.items():
        choices = [original]+[replacement.get(pid, original) for replacement in replacements.values()]
        combined[pid] = min(choices, key=len)
    portfolios['combined'] = pilot.export_verified(out/'best_combined.csv', base, combined)

    by_config = {}
    per_id = defaultdict(dict)
    for arm, compiler in configs:
        label=f'{arm}-{compiler}'
        selected=[r for r in rows if r.get('config')==label]
        gain=sum(r['saved'] for r in selected)
        cpu=sum(r['cpu'] for r in selected)
        by_config[label]=dict(saved=gain, wins=sum(r['saved']>0 for r in selected), cpu=cpu,
                              rate=60*gain/cpu if cpu else 0,
                              cpu_generation=sum(r.get('cpu_generation') or 0 for r in selected),
                              cpu_compilation=sum(r.get('cpu_compilation') or 0 for r in selected),
                              cpu_replay_validation=sum(r.get('cpu_replay_validation') or 0 for r in selected),
                              errors=sum(r['status']=='error' for r in selected),
                              budget_exhausted=sum(r['status']=='budget_exhausted' for r in selected),
                              checkpoints={str(s):sum(r.get(f'at_{s}',r['baseline_instructions'])
                                                       for r in selected) for s in (1,3,10)},
                              portfolio_instructions=portfolios[label])
        for r in selected:
            per_id[r['puzzle_id']][label]=r['saved']
    best_c1 = {pid:max((s for key,s in vals.items() if key.endswith('-C1')),default=0)
               for pid,vals in per_id.items()}
    best_c0 = {pid:max((s for key,s in vals.items() if key.endswith('-C0')),default=0)
               for pid,vals in per_id.items()}
    summary=dict(run_id=out.name, baseline='current_31656', baseline_instructions=31656,
                 baseline_programs=200, pilot_ids=ids, candidate_bank=dict(graphs=len(graphs),
                 templates=len(shapes), graph_cpu=graph_cpu, template_cpu=template_cpu,
                 roots_truncated=roots_truncated), seconds_per_receiver_config=seconds,
                 configurations=by_config, portfolios=portfolios,
                 C1_minus_C0_savings=sum(best_c1.values())-sum(best_c0.values()),
                 combined_savings=31656-portfolios['combined'],
                 combined_programs=200, combined_validation=verify(data,out/'best_combined.csv'),
                 errors=sum(r['status']=='error' for r in rows),
                 statuses=dict(Counter(r['status'] for r in rows)))
    (out/'summary.json').write_text(json.dumps(summary, indent=2)+'\n')

    hash_paths=[data, baseline_path, PILOT/'manifest.json', PILOT/'events.jsonl.gz',
                ROOT/'reports/four_backward_practice/E1.csv',
                ROOT/'reports/four_backward_practice/E2.csv',
                ROOT/'reports/four_backward_practice/E3.csv',
                ROOT/'reports/four_backward_practice/E4.csv',
                Path(__file__), Path(pilot.__file__), Path(pilot.exp.__file__),
                ROOT/'scripts/dag_scheduling_experiment.py',
                ROOT/'elf_calculator/optimizers/elf_schedule_select.py']
    manifest=dict(run_id=out.name, stage='end_to_end', source_run=PILOT.name,
                  baseline_path=str(baseline_path.relative_to(ROOT)),
                  baseline_sha256=hashlib.sha256(baseline_path.read_bytes()).hexdigest(),
                  sample_manifest_ids=ids, sample_selection='reused verbatim from archived pilot; no re-selection',
                  donor_exclusion='same 20 held-out IDs; E1-E4 bank from practice only',
                  compiler_modes=['C0:S0','C1:S0/S1/S3'],seconds_per_receiver_config=seconds,
                  cpu_budget_includes=['candidate generation','matching','adaptation','compilation','replay'],
                  preparation_cpu_charged_per_arm={k:v/len(ids) for k,v in prep.items()},
                  cpu_measure='time.process_time',python=platform.python_version(),
                  source_sha256={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest()
                                 for p in hash_paths},summary=summary)
    (out/'manifest.json').write_text(json.dumps(manifest, indent=2)+'\n')
    lines=['# Piloto end-to-end E0/E1/E2 con C0/C1','',
           f"Baseline actual congelado: 31656 instrucciones; muestra archivada de 20 IDs.",'',
           '| Configuración | Ahorro | IDs con ahorro | CPU (s) | Generación | Compilación | Replay | Errores | Cartera 200 |',
           '|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    for label, value in by_config.items():
        lines.append(f"| {label} | {value['saved']} | {value['wins']} | {value['cpu']:.3f} | "
                     f"{value['cpu_generation']:.3f} | {value['cpu_compilation']:.3f} | "
                     f"{value['cpu_replay_validation']:.3f} | {value['errors']} | {value['portfolio_instructions']} |")
    lines += ['', f"Cartera combinada validada: {summary['combined_validation'][0]} IDs, "
              f"{summary['combined_validation'][1]} instrucciones; ahorro {summary['combined_savings']}.",
              f"Diferencia agregada de ahorro C1−C0, usando el mejor brazo por receptor: "
              f"{summary['C1_minus_C0_savings']} instrucciones.",
              'Los resultados de cada configuración parten de la misma cartera; la combinación final selecciona el programa más corto validado por ID.']
    (out/'report.md').write_text('\n'.join(lines)+'\n')
    return summary


def run_frozen(out):
    puzzle, original, input_hash, old_manifest, cases = load_archived_candidates()
    frozen_path = out/'frozen_candidates.jsonl'
    write_frozen_candidates(frozen_path, puzzle, original, input_hash, old_manifest, cases)
    rows = []
    events_path = out/'events.jsonl'
    with events_path.open('x', encoding='utf-8') as events:
        for candidate_id, graph in sorted(cases.items()):
            started = process_time()
            result = compile_candidate(puzzle, original, graph)
            row = {k: v for k, v in result.items() if k not in ('c0_code', 'c1_code', 'selected')}
            row['puzzle_id'] = puzzle.id
            row['candidate_id'] = candidate_id
            row['validation_status'] = result['status']
            row['cpu_total'] = process_time()-started
            rows.append(row)
            events.write(json.dumps(dict(event='frozen_candidate_compiled', **row),
                                    sort_keys=True, separators=(',', ':'))+'\n')
    fields = list(dict.fromkeys(k for row in rows for k in row))
    with (out/'compilation_results.csv').open('x', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    summary = dict(candidates=len(rows), programs=1, baseline_instructions=len(original),
                   C0_instructions=[r['c0_instructions'] for r in rows],
                   C1_instructions=[r['c1_instructions'] for r in rows],
                   compiler_savings=[r['compiler_savings'] for r in rows],
                   C0_selected=[r['c0_selected_instructions'] for r in rows],
                   C1_selected=[r['c1_selected_instructions'] for r in rows],
                   C1_wins=sum(r['c1_instructions'] < r['c0_instructions'] for r in rows),
                   total_cpu=sum(r['cpu_total'] for r in rows),
                   cpu_s0=sum(r['cpu_s0'] or 0 for r in rows),
                   cpu_multistrategy=sum(r['cpu_multistrategy'] or 0 for r in rows),
                   all_valid=all(r['validation_status'] == 'valid' for r in rows))
    (out/'summary.json').write_text(json.dumps(summary, indent=2)+'\n')
    inputs = {
        'practice_puzzles.csv': ROOT/'practice_puzzles.csv',
        'baseline_31830': ROOT/'reports/shared_factors_practice/portfolio.csv',
        'pilot_manifest': PILOT/'manifest.json',
        'pilot_events': PILOT/'events.jsonl.gz',
        'selector': ROOT/'elf_calculator/optimizers/elf_schedule_select.py',
        'scheduler': ROOT/'scripts/dag_scheduling_experiment.py',
    }
    manifest = dict(run_id=out.name, stage='frozen_candidates', source_run=PILOT.name,
                    source_manifest=old_manifest, source_hashes={k: hashlib.sha256(v.read_bytes()).hexdigest()
                                                                 for k,v in inputs.items()},
                    historical_baseline_sha256=input_hash, baseline_instructions=len(original),
                    candidate_count=len(cases), compiler_modes=['C0:S0', 'C1:S0/S1/S3'],
                    candidate_filter='Only archived candidates with positive recorded DAG reduction; no physical-length filter',
                    python=platform.python_version(), result=summary)
    (out/'manifest.json').write_text(json.dumps(manifest, indent=2)+'\n')
    lines = ['# Reevaluación de transferencia: candidatos congelados', '',
             f"Candidatos reconstruidos desde `{PILOT.relative_to(ROOT)}`: {len(rows)}.",
             f"Baseline histórico: {len(original)} instrucciones, puzzle {puzzle.id}.", '',
             '| Candidato | Nodos DAG | C0: S0 | C0 con fallback | C1: mejor S0/S1/S3 | C1 con fallback | Ganancia compilador | CPU S0 | CPU S0/S1/S3 |',
             '|---|---:|---:|---:|---:|---:|---:|---:|']
    for r in rows:
        lines.append(f"| {r['candidate_id'][:12]} | {r['dag_nodes']} | {r['c0_instructions']} | "
                     f"{r['c0_selected_instructions']} | {r['c1_instructions']} | "
                     f"{r['c1_selected_instructions']} | {r['compiler_savings']} | "
                     f"{r['cpu_s0']:.4f} | {r['cpu_multistrategy']:.4f} |")
    lines += ['', '*C0 selecciona entre el programa original y S0; C1 selecciona entre original, S0, S1 y S3.',
              f"Ahorro C1 frente a C0 en {summary['C1_wins']}/{len(rows)} candidatos. Todos válidos: {summary['all_valid']}.",
              f"CPU agregada S0 {summary['cpu_s0']:.3f}s; C1 {summary['cpu_multistrategy']:.3f}s; "
              f"costo total medido {summary['total_cpu']:.3f}s."]
    (out/'report.md').write_text('\n'.join(lines)+'\n')
    return summary


def run_archived_candidate_corpus(out, seconds=10, resume=None):
    """Rebuild every archived C0-compiled candidate and compare it with C1."""
    from collections import Counter, defaultdict
    from scripts import recipe_transfer_pilot as pilot
    from scripts import experimental_recipe_transfer as exp
    from scripts.validate_submission import verify

    with (PILOT/'manifest.json').open() as f:
        old_manifest=json.load(f)
    baseline_path=ROOT/'reports/shared_factors_practice/portfolio.csv'
    if verify(ROOT/'practice_puzzles.csv',baseline_path)!=(200,31830):
        raise ValueError('Historical 31,830 baseline failed replay')
    base=read_portfolio(baseline_path)
    with (ROOT/'practice_puzzles.csv').open(newline='',encoding='utf-8') as f:
        raw=list(csv.DictReader(f))
    puzzles={r['id']:pilot.Puzzle.from_dict(r) for r in raw}
    expected=defaultdict(dict)
    with gzip.open(PILOT/'events.jsonl.gz','rt',encoding='utf-8') as f:
        for line in f:
            event=json.loads(line)
            if (event.get('candidate_dag_nodes') is not None and event.get('replay_valid') is True
                    and event.get('rejection_reason')=='no_instruction_reduction'):
                expected[event['arm']].setdefault(event['puzzle_id'],{})[
                    event['candidate_signature']]=event
    sample=old_manifest['pilot']
    graphs,shapes,graph_cpu,template_cpu,truncated=pilot.make_bank(puzzles,set(sample))
    prep={'E0':graph_cpu,'E1':graph_cpu+template_cpu,'E2':0.0}
    found={}
    if resume:
        for line in Path(resume).open(encoding='utf-8'):
            row=json.loads(line)
            pid=row['puzzle_id']; own=exp.recipes(puzzles[pid],base[pid])
            graph=row.pop('dag',None)
            if graph is not None:
                row['patch']={str(v):list(rule) for v,rule in graph.items()
                              if own.get(int(v))!=tuple(rule)}
            row['origins']=set(row['origins'])
            found[pid,row['candidate_id']]=row
    collected_cpu=0.0
    for index,pid in enumerate(sample):
        order=pilot.ARMS[index%3:]+pilot.ARMS[:index%3]
        for arm in order:
            if pid not in expected[arm]:
                continue
            wanted={sig:event for sig,event in expected[arm][pid].items()
                    if arm not in found.get((pid,sig),{}).get('origins',set())}
            if not wanted:
                continue
            def sink(puzzle_id, candidate_arm, signature, root, patch, info, anchors):
                if signature not in wanted:
                    return
                own=exp.recipes(puzzles[puzzle_id],base[puzzle_id])
                graph=own|patch
                closure=exp.ordered(puzzles[puzzle_id].starting_values,
                                    puzzles[puzzle_id].targets,graph)
                if closure is None or len(closure)!=wanted[signature]['candidate_dag_nodes']:
                    raise ValueError(f'Archived candidate closure mismatch: {signature}')
                exact={v:graph[v] for v in closure}
                key=(puzzle_id,signature)
                record=dict(puzzle_id=puzzle_id,arm=candidate_arm,
                            candidate_id=signature,candidate_signature=signature,
                            receiver_root=root,anchor_signature=hashlib.sha256(
                                json.dumps(anchors,separators=(',',':')).encode()).hexdigest(),
                            anchors=anchors,donor_id=info.get('donor_id'),
                            template_id=info.get('template_id'),
                            substituted_leaf=info.get('substituted_leaf'),
                            adapter_type=info.get('adapter_type'),adapter_cost=info.get('adapter_cost'),
                            dag_hash=candidate_graph_hash(exact),dag_nodes=len(exact),
                            patch={str(v):list(rule) for v,rule in patch.items()},
                            baseline_program_hash=hashlib.sha256(json.dumps(
                                base[puzzle_id],separators=(',',':')).encode()).hexdigest(),
                            old_instructions=wanted[signature]['candidate_instructions'],
                            old_rejection=wanted[signature]['rejection_reason'])
                if key in found:
                    found[key]['origins'].add(candidate_arm)
                else:
                    record['origins']={candidate_arm}
                    found[key]=record
            started=process_time()
            _,rebuild_stats=pilot.run_arm(puzzles[pid],base[pid],arm,graphs,shapes,seconds,
                          prep[arm]/len(sample),lambda _:None,out.name,
                          compiler_mode='C0',candidate_sink=sink)
            collected_cpu+=process_time()-started
            print(f"reconstructed {pid} {arm}: {len(wanted)} target signatures, "
                  f"{rebuild_stats['status']}",flush=True)

    frozen=out/'frozen_candidates.jsonl'
    with frozen.open('x',encoding='utf-8') as f:
        for row in sorted(found.values(),key=lambda r:(r['puzzle_id'],r['candidate_id'])):
            row['origins']=sorted(row['origins'])
            f.write(json.dumps(row,sort_keys=True,separators=(',',':'))+'\n')

    source_wanted={(a,pid,sig) for a,per_id in expected.items()
                   for pid,candidates in per_id.items() for sig in candidates}
    source_found={(a,row['puzzle_id'],row['candidate_id']) for row in found.values()
                  for a in row['origins']}
    missing=source_wanted-source_found

    outputs={a:{'C0':{},'C1':{}} for a in pilot.ARMS}
    per_arm_counts=Counter()
    counters=Counter(); cpu_s0=0.0; cpu_multi=0.0; compiled_count=0
    result_fields=['candidate_id','dag_hash','dag_nodes','baseline_instructions','s0_instructions',
                   's1_instructions','s3_instructions','c0_instructions','c0_selected_instructions',
                   'c0_winner','c1_instructions','c1_winner','c1_selected_instructions',
                   'compiler_savings','winner','cpu_s0','cpu_multistrategy','strategy_cpu','errors',
                   'status','puzzle_id','origins','old_instructions','replay_valid']
    with frozen.open(encoding='utf-8') as candidates, \
         (out/'compilation_results.csv').open('x',newline='',encoding='utf-8') as result_file:
        writer=csv.DictWriter(result_file,fieldnames=result_fields);writer.writeheader()
        for line in candidates:
            row=json.loads(line); p=puzzles[row['puzzle_id']]
            own=exp.recipes(p,base[p.id]); patch={int(v):tuple(rule) for v,rule in row['patch'].items()}
            graph=own|patch
            closure=exp.ordered(p.starting_values,p.targets,graph)
            if closure is None:raise ValueError(f"Frozen candidate became cyclic: {row['candidate_id']}")
            graph={v:graph[v] for v in closure}
            if candidate_graph_hash(graph)!=row['dag_hash']:
                raise ValueError(f"Frozen candidate hash mismatch: {row['candidate_id']}")
            result=compile_candidate(p,base[p.id],graph)
            candidate_row={k:v for k,v in result.items()
                           if k not in ('c0_code','c1_code','selected','dag')}
            candidate_row.update(puzzle_id=p.id,candidate_id=row['candidate_id'],
                                 origins=sorted(row['origins']),old_instructions=row['old_instructions'],
                                 replay_valid=True)
            writer.writerow({k:json.dumps(v,sort_keys=True) if isinstance(v,(dict,list)) else v
                             for k,v in candidate_row.items()})
            compiled_count+=1; cpu_s0+=result['cpu_s0'] or 0; cpu_multi+=result['cpu_multistrategy'] or 0
            counters['c1_shorter_than_s0']+=int(result['c1_instructions'] is not None and
                result['c0_instructions'] is not None and result['c1_instructions']<result['c0_instructions'])
            counters['compiler_savings']+=max(0,result['compiler_savings'] or 0)
            for arm in row['origins']:
                per_arm_counts[arm]+=1
                for compiler,key in [('C0','c0_code'),('C1','c1_code')]:
                    code=result[key]
                    if code is not None and len(code)<len(base[p.id]):
                        old=outputs[arm][compiler].get(p.id,base[p.id])
                        if len(code)<len(old):outputs[arm][compiler][p.id]=code
            if compiled_count%1000==0:print(f'compiled {compiled_count}',flush=True)
    portfolios={}
    for arm in pilot.ARMS:
        for compiler in ('C0','C1'):
            label=f'{arm}-{compiler}'
            portfolios[label]=pilot.export_verified(out/(label.replace('-','_')+'.csv'),base,
                                                       outputs[arm][compiler])
    combined={}
    for pid,original in base.items():
        choices=[original]
        for arm in pilot.ARMS:
            for compiler in ('C0','C1'):
                choices.append(outputs[arm][compiler].get(pid,original))
        combined[pid]=min(choices,key=len)
    portfolios['combined']=pilot.export_verified(out/'best_combined.csv',base,combined)
    summary=dict(source_candidates={arm:sum(map(len,per_id.values()))
                                    for arm,per_id in expected.items()},
                 reconstructed_by_arm=dict(per_arm_counts),unique_frozen_candidates=len(found),
                 missing_signatures_by_arm={arm:sum(1 for a,_,_ in missing if a==arm)
                                            for arm in pilot.ARMS},
                 replayed_candidate_count=compiled_count,
                 compiled_with_s0=compiled_count,
                 c1_shorter_than_s0=counters['c1_shorter_than_s0'],
                 c1_compiler_savings=counters['compiler_savings'],
                 c0_savings_by_arm={a:sum(len(base[pid])-len(code)
                                         for pid,code in outputs[a]['C0'].items()) for a in pilot.ARMS},
                 c1_savings_by_arm={a:sum(len(base[pid])-len(code)
                                         for pid,code in outputs[a]['C1'].items()) for a in pilot.ARMS},
                 collection_cpu=collected_cpu, compilation_cpu_s0=cpu_s0,
                 compilation_cpu_multistrategy=cpu_multi,
                 portfolios=portfolios,all_portfolios_valid=True,
                 exact_reconstruction=not missing)
    (out/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    paths=[ROOT/'practice_puzzles.csv',baseline_path,PILOT/'manifest.json',PILOT/'events.jsonl.gz',
           ROOT/'reports/four_backward_practice/E1.csv',ROOT/'reports/four_backward_practice/E2.csv',
           ROOT/'reports/four_backward_practice/E3.csv',ROOT/'reports/four_backward_practice/E4.csv',
           Path(__file__),Path(pilot.__file__),Path(pilot.exp.__file__)]
    manifest=dict(run_id=out.name,stage='archived_c0_candidate_corpus',source_run=PILOT.name,
                  source_manifest=old_manifest,baseline_path=str(baseline_path.relative_to(ROOT)),
                  baseline_sha256=hashlib.sha256(baseline_path.read_bytes()).hexdigest(),
                  exact_old_candidate_rule='candidate_instructions present, replay_valid true, rejection no_instruction_reduction',
                  candidate_generation='deterministic archived arms with candidate sink; missing historical signatures resumed with extended reconstruction budget',
                  resume_input_sha256=(hashlib.sha256(Path(resume).read_bytes()).hexdigest() if resume else None),
                  candidate_compilation='same frozen producer DAG passed to S0 and S0/S1/S3',
                  hashes={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths},
                  summary=summary)
    (out/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    lines=['# Reevaluación de candidatos compilados por el piloto histórico','',
           f"Se reconstruyeron {len(found)} DAG candidatos únicos desde las firmas del piloto archivado; "
           f"faltan {len(missing)} firmas de origen.",'',
           '| Brazo de origen | Firmas esperadas | Reconstruidas | Ahorro cartera C0 | Ahorro cartera C1 |',
           '|---|---:|---:|---:|---:|']
    for arm in pilot.ARMS:
        lines.append(f"| {arm} | {summary['source_candidates'].get(arm,0)} | "
                     f"{summary['reconstructed_by_arm'].get(arm,0)} | "
                     f"{summary['c0_savings_by_arm'][arm]} | {summary['c1_savings_by_arm'][arm]} |")
    lines += ['',f"Candidatos cuyo C1 fue menor que C0: {summary['c1_shorter_than_s0']} / {compiled_count}.",
              f"Ahorro acumulado de longitudes C0→C1 entre candidatos: {summary['c1_compiler_savings']} (no suma de cartera).",
              f"CPU de reconstrucción: {collected_cpu:.2f}s; compilación S0 {summary['compilation_cpu_s0']:.2f}s; "
              f"compilación multiestrategia {summary['compilation_cpu_multistrategy']:.2f}s.",
              'Los seis CSV son carteras completas sobre el baseline histórico de 31.830, con fallback al programa inicial.']
    (out/'report.md').write_text('\n'.join(lines)+'\n')
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--frozen-only', action='store_true')
    parser.add_argument('--all-archived-candidates', action='store_true')
    parser.add_argument('--resume-frozen', type=Path)
    parser.add_argument('--end-to-end', action='store_true')
    parser.add_argument('--seconds', type=float, default=10)
    args = parser.parse_args()
    parent = ROOT/'reports/recipe_reassessment/runs'
    parent.mkdir(parents=True, exist_ok=True)
    out = Path(mkdtemp(prefix='reassessment_', dir=parent))
    print(out, flush=True)
    if args.end_to_end:
        summary=run_end_to_end(out,args.seconds)
    elif args.all_archived_candidates:
        summary=run_archived_candidate_corpus(out,args.seconds,args.resume_frozen)
    else:
        summary=run_frozen(out)
    print(json.dumps(summary), flush=True)


if __name__ == '__main__':
    main()

"""Validation and independent replay for frozen G9 artifacts."""
import argparse
import csv
import hashlib
import itertools
import math
import json
import sys
from collections import Counter, defaultdict, deque
from pathlib import Path
from time import process_time

from elf_calculator.constructors.elf_baselines import Puzzle
from elf_calculator.optimizers.elf_partial import recipes
from scripts.validate_submission import verify

HERE = Path(__file__).resolve().parent
CYCLE = HERE.parent
ROOT = HERE.parents[4]
sys.path.extend((str(CYCLE.parent / 'cycle_g6a_7wdnoib5/validator'),
                 str(CYCLE.parent / 'cycle_g8_exact01/validator')))
from validate_g6 import audit_dag, canonical, parse_graph, program_realizes_graph, reachable, unique_values
from validate_g8 import validate_program_g8
from validate_cycle import digest, write_json, write_portfolio
from scripts.global_regions import signature


def incumbent_dag(puzzle, code):
    validate_program_g8(puzzle, code)
    live, _ = reachable(recipes(puzzle, code), set(puzzle.starting_values), puzzle.targets)
    checked, _ = audit_dag(puzzle.starting_values, puzzle.targets,
                           [(v, *r) for v,r in live.items()], puzzle.value_limit)
    return checked


def audit_contract(puzzle, code, region):
    original = incumbent_dag(puzzle, code)
    nodes = unique_values(region['nodes'])
    if not nodes or not nodes <= original.keys():
        raise ValueError('region nodes are absent from the live incumbent')
    survivors = {v: r for v, r in original.items() if v not in nodes}
    inputs = {q for v in nodes for q in original[v][1:] if q not in nodes}
    external = {(q,v) for v,r in survivors.items() for q in r[1:] if q in nodes}
    outputs = nodes & set(puzzle.targets) | {q for q,_ in external}
    if unique_values(region['inputs']) != inputs:
        raise ValueError('inputs disagree with incumbent boundary')
    dependencies, _ = reachable(original, set(puzzle.starting_values), inputs)
    if nodes & dependencies.keys():
        raise ValueError('boundary input depends on a removed producer')
    if not outputs or unique_values(region['outputs']) != outputs:
        raise ValueError('outputs disagree with incumbent or surviving consumers')
    if 'external_consumers' in region and {tuple(e) for e in region['external_consumers']} != external:
        raise ValueError('external consumers disagree with incumbent')
    if 'region_size' in region and region['region_size'] != len(nodes):
        raise ValueError('region size disagrees with incumbent')
    if 'region_id' in region:
        raw = [[v, *original[v]] for v in sorted(nodes)]
        expected = signature([puzzle.id,raw,[list(e) for e in sorted(external)],sorted(outputs)])
        if region['region_id'] != expected:
            raise ValueError('region ID does not match incumbent producers and boundary')
    return original, survivors


def audit_replacement(puzzle, code, region, path, grafted=None):
    original, survivors = audit_contract(puzzle, code, region)
    local = audit_path(puzzle, region, path)
    # A replacement may reuse an already-surviving numeric value, preserving
    # the existing producer so that its cost and dependencies remain explicit.
    seeds = set(puzzle.starting_values)
    union = {v:r for v,r in local.items() if v not in seeds} | survivors
    live, _ = reachable(union, seeds, puzzle.targets)
    global_graph, _ = audit_dag(seeds, puzzle.targets, [(v,*r) for v,r in live.items()], puzzle.value_limit)
    if grafted is not None:
        checked, _ = audit_dag(seeds, puzzle.targets, grafted, puzzle.value_limit)
        if canonical(checked) != canonical(global_graph):
            raise ValueError('grafted DAG differs from priority-preserving union')
    return dict(regional_before=len(region['nodes']), regional_after=len(local),
                global_before=len(original), global_after=len(global_graph))


def exhaustive_smaller(inputs, outputs, limit, strict_upper, state_cap=100_000):
    """Exhaustively audit short monotone value-set searches.

    Each step adds a fresh value and may use either operand twice. Any
    physically valid program of the same length gives a monotone prefix by
    retaining all values and omitting duplicates. A fully exhausted relaxed
    search thus certifies the corresponding physical lower bound as well.
    """
    if limit < 1 or any(type(x) is not int or not 1 <= x <= limit
                       for x in itertools.chain(inputs, outputs)):
        raise ValueError('invalid reference domain')
    first = frozenset(inputs)
    goals = frozenset(outputs)
    queue = deque([(first, 0)])
    seen = {first}
    expanded = 0
    while queue:
        values, depth = queue.popleft()
        if depth >= strict_upper:
            continue
        if goals <= values:
            return dict(found=True, exhaustive=True, expanded=expanded, length=depth)
        if depth + 1 >= strict_upper:
            continue
        if expanded >= state_cap:
            return dict(found=False, exhaustive=False, expanded=expanded)
        expanded += 1
        for a,b in itertools.combinations_with_replacement(sorted(values),2):
            reached = {a+b, a*b, b-a}
            if b%a == 0:
                reached.add(b//a)
            for v in reached-values:
                if 1 <= v <= limit:
                    complete = values | {v}
                    if complete not in seen:
                        seen.add(complete)
                        queue.append((complete, depth+1))
    return dict(found=False, exhaustive=True, expanded=expanded)


def read_jsonl(path):
    with path.open(encoding='utf-8') as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def index(path):
    rows = {}
    for row in read_jsonl(path):
        identifier = row['id']
        if identifier in rows:
            raise ValueError(f'Duplicate instance {identifier}')
        rows[identifier] = row
    if not rows:
        raise ValueError(f'No rows in {path}')
    return rows


def manifest_read():
    manifest = json.loads((CYCLE/'manifest.json').read_text())
    source = ROOT/'reports/public_frontier_128182/sources.csv'
    with source.open(newline='',encoding='utf-8') as stream:
        provenance = list(csv.DictReader(stream))
    blocked = {r['id'] for r in provenance if r['source']=='tkm2261'}
    historical = sum(int(r['instructions']) for r in provenance)
    if (len(blocked) != 36 or blocked != set(manifest['excluded'])
            or historical != manifest['historical'] or historical != 128182):
        raise ValueError('historical score or provenance does not match frozen metadata')
    for path, expected in manifest['sha256'].items():
        if digest(ROOT/path) != expected:
            raise ValueError(f'Changed immutable input {path}')
    return manifest


def read_baselines(manifest):
    data = {}
    for kind, spec in manifest['datasets'].items():
        puzzle_path = ROOT/spec['puzzles']
        baseline_path = ROOT/spec['baseline']
        with puzzle_path.open(newline='',encoding='utf-8') as stream:
            rows = [Puzzle.from_dict(r) for r in csv.DictReader(stream)]
        puzzles = {p.id: p for p in rows}
        if len(rows) != len(puzzles) or set(puzzles) != set(spec['ids']):
            raise ValueError('puzzle coverage mismatch')
        if kind == 'scored' and set(puzzles) & set(manifest['excluded']):
            raise ValueError('unauthorized scored IDs')
        with baseline_path.open(newline='',encoding='utf-8') as stream:
            programs = {}
            for row in csv.DictReader(stream):
                pid = row['id']
                if pid in programs:
                    raise ValueError(f'duplicate baseline program {pid}')
                validate_program_g8(puzzles[pid], row['program'])
                programs[pid] = json.loads(row['program'])
        expected = (200,31325) if kind == 'practice' else (97,12372)
        if verify(puzzle_path, baseline_path) != expected or expected[1] != spec['total']:
            raise ValueError(f'Score mismatch {kind}')
        data[kind] = puzzles,programs,puzzle_path
    return data


def blind_public(row):
    """Reject witness-shaped keys even under extra nested metadata."""
    banned = {'witness', 'witnesses', 'solution', 'optimal_program', 'shorter_program',
              'original_graph', 'candidate_program', 'proof'}
    if isinstance(row, dict):
        if any(key.lower() in banned for key in row):
            raise ValueError('witness-shaped field in public test input')
        for value in row.values():
            blind_public(value)
    elif isinstance(row,list):
        for value in row:
            blind_public(value)


def audit_known(public_path, witnesses_path, manifest):
    if public_path.resolve() == witnesses_path.resolve():
        raise ValueError('public and private witness files must be distinct')
    public = index(public_path)
    witnesses = index(witnesses_path)
    if public.keys() != witnesses.keys():
        raise ValueError('Benchmark and witness IDs differ')
    bm = json.loads((public_path.parent/'manifest.json').read_text())
    for path, expected in bm['inputs'].items():
        if digest(ROOT/path) != expected:
            raise ValueError(f'Benchmark source was modified: {path}')
    for path in (public_path,witnesses_path):
        if digest(path) != bm['artifacts'][path.name]:
            raise ValueError(f'Benchmark file was modified: {path}')
    splits = {c['id']:(c['split'],c['class']) for c in bm['cases']}
    if splits != {pid:(r['split'],r['class']) for pid,r in public.items()}:
        raise ValueError('Public split differs from frozen manifest')
    cached_sources = {}
    seen_originals = set()
    with (ROOT/manifest['datasets']['practice']['puzzles']).open(newline='',encoding='utf-8') as stream:
        practice = {p.id:p for p in map(Puzzle.from_dict,csv.DictReader(stream))}
    audited = []
    for pid, row in public.items():
        blind_public(row)
        witness = witnesses[pid]
        puzzle = Puzzle.from_dict(row['puzzle'])
        if pid != puzzle.id or row['class'] not in ('A','B','C') or row['split'] not in ('development','calibration','holdout'):
            raise ValueError(f'Invalid public metadata for {pid}')
        provenance = witness.get('provenance', {})
        if any(blocked in str(provenance) for blocked in manifest['excluded']):
            raise ValueError(f'Blocked provenance for {pid}')
        source_code = row['incumbent']
        shorter = witness['program']
        old = incumbent_dag(puzzle, source_code)
        new = incumbent_dag(puzzle, shorter)
        if len(shorter) >= len(source_code):
            raise ValueError(f'Known witness is not strictly better for {pid}')
        proof = None
        claim = witness['proof']
        if witness['known_savings'] != len(source_code)-len(shorter):
            raise ValueError(f'False known savings for {pid}')
        if row['class'] == 'A':
            proof = exhaustive_smaller(puzzle.starting_values,puzzle.targets,puzzle.value_limit,len(shorter))
            if proof['found'] or not proof['exhaustive'] or claim['lower_bound'] != len(shorter):
                raise ValueError(f'Cannot certify class A optimum for {pid}')
        else:
            source_id = provenance['source_id']
            if source_id in seen_originals or source_id not in practice:
                raise ValueError(f'Duplicate or unauthorized practice source for {pid}')
            seen_originals.add(source_id)
            source = practice[source_id]
            if (puzzle.starting_values,puzzle.targets,puzzle.value_limit) != (source.starting_values,source.targets,source.value_limit):
                raise ValueError(f'Public puzzle semantics differ from source for {pid}')
            for name, program in (('witness',shorter),('incumbent',source_code)):
                if name not in provenance and row['class']=='B' and name=='incumbent':
                    continue
                descriptor = provenance[name]
                path = descriptor['path']
                if bm['inputs'].get(path)!=descriptor['sha256'] or digest(ROOT/path)!=descriptor['sha256']:
                    raise ValueError(f'Unauthorized or changed historical source for {pid}')
                if path not in cached_sources:
                    with (ROOT/path).open(newline='',encoding='utf-8') as stream:
                        cached_sources[path]={r['id']:json.loads(r['program']) for r in csv.DictReader(stream)}
                if cached_sources[path].get(source_id)!=program:
                    raise ValueError(f'Program does not match historical source for {pid}')
        if row['class']=='B':
            affected = unique_values(claim['removed_producers'])
            dag, _ = audit_dag(puzzle.starting_values,puzzle.targets,claim['original_reachable_graph'],puzzle.value_limit)
            if (len(new)>=len(old) or len(old)!=len(source_code) or not affected <= old.keys()
                    or not 5 <= len(affected) <= 12 or canonical(dag)!=canonical(new)):
                raise ValueError(f'Class B witness does not reverse live structural degradation for {pid}')
        audited.append(dict(id=pid,split=row['split'],class_name=row['class'],before=len(source_code),
                            witness=len(shorter),known=len(source_code)-len(shorter),
                            dag_incumbent=len(old),dag_witness=len(new),exact_reference=proof,
                            degradation=claim.get('degradation'),difficulty=row.get('difficulty',{})))
    return public,audited


def audit_path(puzzle, region, path):
    known = set(region['inputs'])
    parsed = parse_graph(path,puzzle.value_limit)
    if len(parsed)>=len(region['nodes']):
        raise ValueError('path does not improve the regional cost')
    for v,_,a,b in path:
        if v in known or a not in known or b not in known:
            raise ValueError('path uses missing dependencies or repeated producer')
        known.add(v)
    if not set(region['outputs']) <= known:
        raise ValueError('path does not cover required outputs')
    live, _ = reachable(parsed, set(region['inputs']), region['outputs'])
    local, _ = audit_dag(region['inputs'], region['outputs'], [(v,*r) for v,r in live.items()], puzzle.value_limit)
    return local


def audit_result(puzzle, baseline, row):
    if row['puzzle_id']!=puzzle.id:
        raise ValueError('result puzzle ID does not match')
    if row['baseline']!=len(baseline):
        raise ValueError('result baseline differs from incumbent')
    cpu = row['cpu_seconds']
    if type(cpu) not in (int,float) or not math.isfinite(cpu) or cpu<0:
        raise ValueError('bad CPU measure')
    original=None
    counts = Counter()
    gains = Counter()
    winners = []
    attempts = []
    program=row['program']
    for trial in row.get('attempts',[]):
        region=trial['region']
        if original is None:
            original=incumbent_dag(puzzle,baseline)
        audit_contract(puzzle,baseline,region)
        status = trial['status']
        if status not in ('SAT','UNSAT','UNKNOWN','TIME_LIMIT'):
            raise ValueError(f'Unexpected regional status {status}')
        counts[status]+=1
        bound = trial.get('lower_bound')
        if bound is not None and (type(bound) is not int or bound<0):
            raise ValueError('invalid lower bound')
        path=trial.get('path')
        if (status=='SAT') != (path is not None):
            raise ValueError('SAT claim and regional path disagree')
        result=dict(status=status,region_id=region.get('region_id'),size=len(region['nodes']),
                    input_count=len(region['inputs']),output_count=len(region['outputs']),
                    shared_producers=region.get('shared_producers'),lower_bound=bound,
                    search_cpu_seconds=trial.get('cpu_seconds'),
                    states_explored=trial.get('states_explored'))
        if status=='UNSAT':
            if trial.get('searched_cutoff',len(region['nodes'])-1) < len(region['nodes'])-1:
                if bound is None or bound < len(region['nodes']):
                    raise ValueError('UNSAT claim exceeds searched model')
            if puzzle.value_limit<=100 and len(region['nodes'])<=6:
                reference = exhaustive_smaller(region['inputs'],region['outputs'],puzzle.value_limit,len(region['nodes']),state_cap=4000)
                if reference['found']:
                    raise ValueError('UNSAT contradicted by exhaustive small reference')
                result['independent_unsat']=reference['exhaustive']
        if path is not None:
            local=audit_path(puzzle,region,path)
            if bound is not None and bound>len(path):
                raise ValueError('advertised lower bound exceeds witness cost')
            result.update(regional_before=len(region['nodes']),regional_after=len(local),
                          candidate_hash=signature(path))
            gains['regional']+=1
            evaluation=trial.get('evaluation')
            if evaluation is None:
                result['validation_status']='region_only'
                result['integration_error']=trial.get('integration_error')
            else:
                metrics=audit_replacement(puzzle,baseline,region,path,evaluation['graph'])
                candidate=evaluation['program']
                replay=validate_program_g8(puzzle,candidate)
                if any(evaluation[key]!=metrics[target] for key,target in {
                    'candidate_regional_cost':'regional_after','global_dag_before':'global_before',
                    'global_dag_after':'global_after'}.items()):
                    raise ValueError('bad structural result accounting')
                if metrics['global_after']>metrics['global_before']:
                    raise ValueError('graft made the global DAG larger')
                if signature(evaluation['graph'])!=evaluation['candidate_hash']:
                    raise ValueError('graft hash does not correspond to original payload')
                if (evaluation['physical_before']!=len(baseline) or evaluation['physical_after']!=replay['steps']
                        or replay['steps']>len(baseline)):
                    raise ValueError('bad physical replay accounting')
                global_saved=metrics['global_before']-metrics['global_after']
                if global_saved:
                    gains['global']+=1
                if replay['steps']<len(baseline):
                    graph=parse_graph(evaluation['graph'],puzzle.value_limit)
                    if not program_realizes_graph(puzzle,candidate,graph):
                        raise ValueError('physical candidate does not realize recorded graft')
                    gains['physical']+=1
                    if candidate==program:
                        winners.append(global_saved)
                result.update(**metrics,validation_status='replayed',
                              physical_before=len(baseline),physical_after=replay['steps'],
                              scheduler=evaluation['winner'])
        attempts.append(result)
    final=len(baseline) if program is None else validate_program_g8(puzzle,program)['steps']
    actual=len(baseline)-final
    if row['final']!=final or row['saved']!=actual or actual<0 or (program is not None and actual<=0):
        raise ValueError('bad physical accounting or non-strict candidate')
    if row['method'] in ('G9','G8-regional') and actual>0 and not winners:
        raise ValueError('physical winner has no corresponding audited regional graph')
    global_gain=max(winners,default=0)
    return dict(id=row['id'],puzzle_id=puzzle.id,split=row['split'],method=row['method'],
                baseline=len(baseline),final=final,saved=actual,program=program,status=row['status'],
                cpu_seconds=cpu,regional_states=dict(counts),regional_gains=dict(gains),
                regional_global_saved=global_gain,attempts=attempts,validation_status='valid',
                time_to_first_improvement_upper_cpu_seconds=cpu if actual>0 else None)


def compare_holdout(known, tried):
    expected={x['id']:x for x in known if x['split']=='holdout'}
    methods=defaultdict(dict)
    for row in tried:
        if row['id'] not in expected or row['id'] in methods[row['method']]:
            raise ValueError('Holdout results have unexpected or duplicate case')
        methods[row['method']][row['id']]=row
    if 'G9' not in methods or any(m.keys()!=expected.keys() for m in methods.values()):
        raise ValueError('Holdout coverage differs across arms')
    scores={}
    for name, method in sorted(methods.items()):
        scores[name]={}
        for class_name in ('all','A','B','C'):
            rows=[x for id,x in method.items() if class_name in ('all',expected[id]['class_name'])]
            improved=sum(x['saved']>0 for x in rows)
            cpu=sum(x['cpu_seconds'] for x in rows)
            saved=sum(x['saved'] for x in rows)
            scores[name][class_name]=dict(
                cases=len(rows),improved=improved,saved=saved,cpu_seconds=cpu,
                recall=(improved/len(rows) if rows else None),
                known_instructions=sum(expected[x['id']]['known'] for x in rows),
                recovered_known_instructions=sum(min(x['saved'],expected[x['id']]['known']) for x in rows),
                cpu_per_improved=cpu/improved if improved else None,
                instructions_per_cpu_hour=3600*saved/cpu if cpu else None,
                false_positive_rate=sum(x.get('validation_status')=='rejected' for x in rows)/len(rows) if rows else None)
    nontrivial=[r['id'] for r in methods['G9'].values() if r['saved'] and r['regional_global_saved']>0]
    controls=[name for name,m in methods.items() if name!='G9'
              and any(r['status'] not in ('ERROR','UNKNOWN','NOT_APPLICABLE','UNAVAILABLE') for r in m.values())
              and scores[name]['all']['recall']<scores['G9']['all']['recall']]
    return dict(promoted=bool(nontrivial and controls),nontrivial_g9_ids=nontrivial,
                beaten_applicable_controls=controls,by_method=scores)


def audit_benchmark_run(path, expected, phase, manifest):
    if phase=='scored':
        decision = CYCLE/'promotion.json'
        if not decision.is_file() or not json.loads(decision.read_text())['promoted']:
            raise ValueError('P3 validation requires prior sealed positive promotion')
    run_config=json.loads((path.parent/'manifest.json').read_text())
    ids=run_config['cases']
    methods=run_config['parameters']['methods']
    if (run_config['parameters']['phase']!=phase or set(ids)!=expected.keys()
            or len(set(ids))!=len(ids) or len(set(methods))!=len(methods)):
        raise ValueError('Run manifest does not represent frozen input coverage')
    expected_input_hash=hashlib.sha256(json.dumps([expected[id][2] for id in ids],sort_keys=True).encode()).hexdigest()
    if expected_input_hash!=run_config['public_inputs_hash']:
        raise ValueError('Run public input hash does not match frozen cases')
    found=set()
    verified=[]
    for row in read_jsonl(path):
        key=row['id'],row['method']
        if key in found or key[0] not in expected or key[1] not in methods or row['split']!=phase:
            raise ValueError(f'Unexpected, duplicate or out-of-scope row {key}')
        found.add(key)
        p,baseline,_=expected[key[0]]
        try:
            checked=audit_result(p,baseline,row)
        except (ValueError,TypeError,KeyError,IndexError,ArithmeticError) as exc:
            checked=dict(id=key[0],puzzle_id=p.id,split=phase,method=key[1],saved=0,
                         baseline=len(baseline),final=len(baseline),regional_global_saved=0,program=None,
                         cpu_seconds=row.get('cpu_seconds',0),status=row['status'],
                         validation_status='rejected',error=str(exc))
        checked['budget_nominal_cpu_s']=run_config['parameters']['seconds']
        verified.append(checked)
    if found!={(id,method) for id in expected for method in methods}:
        raise ValueError('Incomplete method-by-case results')
    return verified


def open_public_expected(path, dataset, scope, phase):
    if dataset is None:
        rows={id:r for id,r in index(path).items() if r['split']==phase}
        return {id:(Puzzle.from_dict(r['puzzle']),r['incumbent'],r) for id,r in rows.items()}
    puzzles,programs,puzzle_path=dataset
    with puzzle_path.open(newline='',encoding='utf-8') as stream:
        rows={r['id']:r for r in csv.DictReader(stream)}
    return {id:(puzzles[id],programs[id],dict(id=id,puzzle=rows[id],incumbent=programs[id],split=phase))
            for id in scope}


def consolidate(data, verified, out):
    out.mkdir(exist_ok=False)
    changes=[]
    summary={}
    for kind,(puzzles,baseline,puzzle_path) in data.items():
        final=dict(baseline)
        selected={}
        for row in verified:
            pid=row['puzzle_id']
            if row['split']!=kind or row['validation_status']!='valid' or not row['saved']:
                continue
            prog=row['program']
            if validate_program_g8(puzzles[pid],prog)['steps']<len(final[pid]):
                final[pid]=prog
                selected[pid]=row['method']
        output=out/(kind+'.csv')
        write_portfolio(output,final)
        count,total=verify(puzzle_path,output)
        if count!=len(puzzles) or total!=sum(map(len,final.values())):
            raise ValueError(f'Consolidated score mismatch for {kind}')
        savings=sum(map(len,baseline.values()))-total
        summary[kind]=dict(ids=count,steps=total,savings=savings,updated=len(selected),sha256=digest(output))
        for pid in sorted(selected):
            before,new=len(baseline[pid]),len(final[pid])
            changes.append(dict(dataset=kind,puzzle_id=pid,method=selected[pid],baseline=before,
                                final=new,saved=before-new,program_sha256=signature(final[pid])))
    with (out/'improvements.csv').open('x',newline='',encoding='utf-8') as file:
        writer=csv.DictWriter(file,fieldnames=['dataset','puzzle_id','method','baseline','final','saved','program_sha256'])
        writer.writeheader()
        writer.writerows(changes)
    return summary


def allowed_run(path):
    path=path.resolve()
    if path.name!='results.jsonl':
        raise ValueError('Expected sealed G9 results.jsonl')
    if path.is_relative_to(CYCLE/'benchmarks'):
        return str(path.parent.relative_to(CYCLE/'benchmarks'))
    if path.is_relative_to(CYCLE/'integration'):
        parts=path.relative_to(CYCLE/'integration').parts
        if len(parts)==3 and parts[0].startswith('r2_') and parts[1] in ('practice','scored'):
            return str(path.parent.relative_to(CYCLE/'integration'))
    raise ValueError('Run result path outside the G9 benchmark area')


def canonical_rules(graph):
    return {(v,*rule) for v,rule in canonical(graph).items()}


def audit_m2(directory, inputs, cohorts, shared, earlier):
    if not directory.is_relative_to(CYCLE/'integration'):
        raise ValueError('M2 directory outside G9 integration')
    config=json.loads((directory/'manifest.json').read_text())
    phase=config['dataset']
    scope=cohorts[phase]['ids']
    if config['cases']!=scope or set(scope)&set(shared['excluded']):
        raise ValueError('M2 cohort does not match frozen IDs')
    if phase=='scored' and not json.loads((CYCLE/'promotion.json').read_text())['promoted']:
        raise ValueError('M2 scored run requires prior promotion')
    for path,expected_hash in config['inputs_sha256'].items():
        if digest(ROOT/path)!=expected_hash:
            raise ValueError(f'M2 input has changed: {path}')
    source_paths=[ROOT/p for p in config['inputs_sha256'] if Path(p).name=='results.jsonl']
    if len(source_paths)!=1:
        raise ValueError('M2 source benchmark not uniquely bound')
    source_path=source_paths[0]
    source_run=allowed_run(source_path)
    by_id=defaultdict(list)
    for row in read_jsonl(source_path):
        by_id[row['id']].append(row)
    validated={(r['id'],r['method']):r for r in earlier if r['run']==source_run}
    if set(by_id)!=set(scope) or any((r['id'],r['method']) not in validated
                                    for rows in by_id.values() for r in rows):
        raise ValueError('M2 source benchmark must be audited before consolidation')
    offered={}
    program_path=directory/'improved.csv'
    with program_path.open(newline='',encoding='utf-8') as stream:
        items=csv.DictReader(stream)
        if items.fieldnames!=['id','program']:
            raise ValueError('invalid M2 portfolio schema')
        for row in items:
            pid=row['id']
            if pid in offered or pid not in scope or None in row:
                raise ValueError('duplicate or unauthorized M2 replacement')
            offered[pid]=row['program']
    puzzles,baseline,_=inputs[phase]
    seen=set()
    verified=[]
    results_path=directory/'results.jsonl'
    for event in read_jsonl(results_path):
        pid=event['puzzle_id']
        if pid not in scope or pid in seen:
            raise ValueError('invalid M2 result coverage')
        seen.add(pid)
        p,base=puzzles[pid],baseline[pid]
        baseline_graph=incumbent_dag(p,base)
        direct=min(len(base),*(r['final'] for r in validated.values() if r['id']==pid))
        if event['baseline']!=len(base) or event['incumbent_direct']!=direct:
            raise ValueError('M2 row baseline differs from independent replay')
        raw=event['graph']
        model=event['model']
        graph=None
        if raw is not None:
            if model is None:
                raise ValueError('M2 DAG without model')
            graph,_=audit_dag(p.starting_values,p.targets,raw,p.value_limit)
            if len(graph)>min(len(base)-1,len(baseline_graph)):
                raise ValueError('M2 circuit exceeds sealed cutoff')
            pool=canonical_rules(baseline_graph)
            for row in by_id[pid]:
                if row['method']!='G9' or validated[(pid,row['method'])]['validation_status']!='valid':
                    continue
                for trial in row.get('attempts',[]):
                    ev=trial.get('evaluation')
                    if ev is not None:
                        pool.update(canonical_rules(parse_graph(ev['graph'],p.value_limit)))
            if not canonical_rules(graph)<=pool:
                raise ValueError('M2 candidate uses producer outside audited finite bank')
        if pid in offered:
            cell=offered.pop(pid)
            length=validate_program_g8(p,cell)['steps']
            program=json.loads(cell)
            if not length<direct or graph is None or not program_realizes_graph(p,program,graph):
                raise ValueError('M2 physical candidate is not a strict replayed improvement')
        else:
            length=direct
            program=None
        if event['marginal_physical_savings']!=direct-length or event['physical_after']!=length:
            raise ValueError('M2 physical savings do not match independent replay')
        verified.append(dict(id=pid,puzzle_id=pid,split=phase,method='G9-M2',run=directory.name,
                             baseline=len(base),final=length,saved=len(base)-length if program else 0,
                             program=program,status=model['status'] if model else event['status'],
                             cpu_seconds=event['evaluation_cpu_seconds'],validation_status='valid',
                             model_scope='finite_bank',structural_witness=len(graph) if graph else None,
                             marginal_physical_savings=direct-length))
    if seen!=set(scope) or offered:
        raise ValueError('M2 run does not cover frozen cohort or exports a candidate without a result row')
    paths=[directory/'manifest.json',results_path,program_path]
    return verified,{str(path.relative_to(ROOT)):digest(path) for path in paths}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--known',action='store_true',help='audit public benchmark and private witness')
    parser.add_argument('--runs',nargs='+',type=Path)
    parser.add_argument('--m2-runs',nargs='+',type=Path)
    parser.add_argument('--output',default='audit',help='new name under validator/')
    parser.add_argument('--consolidate',action='store_true')
    args = parser.parse_args()
    start=process_time()
    before=manifest_read()
    inputs=read_baselines(before)
    baseline = {kind:dict(ids=len(p),steps=sum(map(len, base.values())))
                for kind,(p,base,_) in inputs.items()}
    print(json.dumps(baseline))
    public=CYCLE/'benchmark/public.jsonl'
    witnesses=CYCLE/'benchmark/witnesses.jsonl'
    own={}
    used={}
    if args.known or args.runs or args.m2_runs:
        _, known=audit_known(public,witnesses,before)
        own.update(known_cases=known,classes=dict(Counter(r['class_name'] for r in known)))
        used.update({str(path.relative_to(ROOT)):digest(path) for path in (public,witnesses,public.parent/'manifest.json')})
    if args.runs or args.m2_runs or args.consolidate:
        all_verified=[]
        cohorts=json.loads((CYCLE/'cohorts.json').read_text())
        for path in args.runs or ():
            path=path.resolve()
            run_name=allowed_run(path)
            stage_manifest=path.parent/'manifest.json'
            phase=json.loads(stage_manifest.read_text())['parameters']['phase']
            expected=open_public_expected(public,inputs.get(phase),cohorts.get(phase,{}).get('ids',[]),phase)
            audited=audit_benchmark_run(path,expected,phase,before)
            for row in audited:
                row['run']=run_name
            all_verified.extend(audited)
            used.update({str(artifact.relative_to(ROOT)):digest(artifact) for artifact in (path,stage_manifest)})
        for directory in args.m2_runs or ():
            audited, paths=audit_m2(directory.resolve(),inputs,cohorts,before,all_verified)
            all_verified.extend(audited)
            used.update(paths)
        own['run_results']=all_verified
        for name in dict.fromkeys(r['run'] for r in all_verified if r['split']=='holdout'):
            rows=[r for r in all_verified if r['run']==name]
            own.setdefault('holdout',{})[name]=compare_holdout(known,rows)
    if args.consolidate:
        own['portfolios']=consolidate(inputs,all_verified,CYCLE/'portfolios'/args.output)
        print(json.dumps(own['portfolios']))
    if args.known or args.runs or args.m2_runs or args.consolidate:
        output=HERE/(args.output+'.json')
        if output.parent!=HERE:
            raise ValueError('Output outside validator directory')
        own['manifest_sha256']=digest(CYCLE/'manifest.json')
        own['source_sha256']=before['sha256']|used
        own['validation_cpu_seconds']=process_time()-start
        own['baseline']=baseline
        own['blindness_scope']='public and evaluator-only files separated by protocol; no OS isolation asserted'
        write_json(output,own)
        print(output)
    if before != manifest_read() or any(digest(ROOT/path)!=value for path,value in used.items()):
        raise ValueError('Input changed during audit')


if __name__ == '__main__':
    main()

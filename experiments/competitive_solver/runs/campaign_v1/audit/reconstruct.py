"""Reconstruct missing G12 banks; never claims reconstructed identity is historical."""
import csv, hashlib, json, resource, sys
from collections import Counter
from pathlib import Path
ROOT=Path(__file__).resolve().parents[5]
sys.path.insert(0,str(ROOT))
G12=ROOT/'experiments/research_coordination/runs/cycle_g12_gap01'
sys.path.insert(0,str(G12/'benchmarks'))
from run_g12_e3_scored import load_scored_predictions
from guided_synthesizer import synthesize_ablation_variant, extract_incumbent_graph
from elf_calculator.constructors.elf_baselines import Puzzle,validate
from scripts.dag_scheduling_experiment import plan
OUT=Path(__file__).resolve().parent

def cpu():
    a=resource.getrusage(resource.RUSAGE_SELF); b=resource.getrusage(resource.RUSAGE_CHILDREN)
    return a.ru_utime+a.ru_stime+b.ru_utime+b.ru_stime

def main():
    source=G12/'benchmarks/e3_scored_results.jsonl'
    historical=[json.loads(x) for x in source.read_text().splitlines()]
    puzzles={r['id']:Puzzle.from_dict(r) for r in csv.DictReader(open(ROOT/'experiments/research_coordination/runs/cycle_43zo97pl/scored_eligible_puzzles.csv'))}
    programs={r['id']:json.loads(r['program']) for r in csv.DictReader(open(G12/'portfolios/scored.csv'))}
    preds=load_scored_predictions(); records=[]; slots=[]; comparisons=[]; t=cpu()
    # Only historical rows with <=0 candidates need reconstruction.
    for row in historical:
        n=row['g12_candidates_le_0']
        for i in range(n):
            slots.append({'puzzle_id':row['puzzle_id'],'historical_slot':i,'tier':row['tier'],'candidate_hash':None,'status':'individual_artifact_not_persisted','source_sha256':hashlib.sha256(source.read_bytes()).hexdigest()})
        if not n: continue
        pid=row['puzzle_id']; p=puzzles[pid]; original=programs[pid]; inc,_=extract_incumbent_graph(p,original); pred=preds[pid]; tier=row['tier']
        budget=10 if tier=='T2' else (2 if tier=='T1' else 1.5)
        result=synthesize_ablation_variant(p,original,variant='C5',budget_s=budget,margin=6 if tier=='T2' else 5,family=pred['predicted_family'] if pred['confidence']>=.7 else 'auto',max_candidates=16,seed=1337 if tier=='T2' else 42)
        selected=[c for c in result['candidates'] if c['structural_gap']<=0]
        comparisons.append({'puzzle_id':pid,'tier':tier,'historical_count':n,'reconstructed_count':len(selected)})
        for c in selected:
            graph={v:(op,a,b) for v,op,a,b in c['producers']}; avail=set(p.starting_values); ext=set(); produced=[]
            for v,op,a,b in c['producers']:
                ext.update({a,b}-avail); avail.add(v)
            costs={}; errors={}; best=None
            for strategy in ('S0','S1','S3'):
                try:
                    code,_=plan(strategy,p,graph,original); validate(p,code); costs[strategy]=len(code)
                    if best is None or len(code)<len(best):best=code
                except Exception as e: errors[strategy]=str(e)
            length=None if best is None else len(best)
            records.append({**c,'artifact_identity':'reconstructed_not_historical','tier':tier,'complete_dag':not ext and set(p.targets)<=avail,'covers_all_targets':set(p.targets)<=avail,'external_dependencies':sorted(ext),'unique_producers':len(graph),'new_recipes_vs_incumbent':sum(inc.get(v)!=r for v,r in graph.items()),'incumbent_physical':len(original),'best_physical':length,'scheduler_lengths':costs,'scheduler_errors':errors,'registers_required':None if best is None else max((max(x[1:]) for x in best),default=-1)+1,'register_requirement_note':'maximum referenced register index plus one, not minimum live width','spill_recomputation_overhead':None if length is None else length-len(graph),'spill':None,'recomputations':None,'m2_status_historical':row['milp_status'],'rejection_reason':'equal_structural_cost_no_physical_gain' if length is not None and length>=len(original) and len(graph)==len(inc) else ('physical_gain' if length is not None and length<len(original) else 'compile_or_spill_loss'),'historical_candidate_match':'unverifiable_missing_historical_hash','source_sha256':hashlib.sha256(source.read_bytes()).hexdigest()})
        print(pid,tier,n,len(selected),flush=True)
    for name,rows in [('historical_slots',slots),('reconstructed_candidates',records),('count_comparison',comparisons)]:
        (OUT/(name+'.jsonl')).write_text(''.join(json.dumps(r)+'\n' for r in rows))
    summary={'historical_count':len(slots),'historical_t1_count':sum(r['tier']!='T2' for r in slots),'historical_t2_count':sum(r['tier']=='T2' for r in slots),'reconstruction_counts_match_all_rows':all(r['historical_count']==r['reconstructed_count'] for r in comparisons),'historical_puzzles':len({r['puzzle_id'] for r in slots}),'reconstructed_count':len(records),'causes':dict(Counter(r['rejection_reason'] for r in records)),'gaps':dict(Counter(r['structural_gap'] for r in records)),'complete':sum(r['complete_dag'] for r in records),'cpu_seconds_including_children':cpu()-t,'historical_identity_recoverable':False,'m2_scope':'finite recipe bank only','physical_s4':'not required if no spill and structural cost equals physical incumbent'}
    (OUT/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    (OUT/'report.md').write_text('# Auditoría G12\n\nLos 176 candidatos históricos no fueron persistidos: E3 guardó conteos por puzzle y hash del ganador incumbente, no los DAG ni hashes de cada candidato. historical_slots.jsonl explicita esta pérdida de trazabilidad. La reconstrucción se distingue del histórico y no establece identidad individual.\n\n'+json.dumps(summary,indent=2)+'\n\nEl código G12 injerta las soluciones parciales sobre el grafo superviviente y verifica todas las metas antes de empaquetar: los candidatos entregados son circuitos completos; el contexto no se contabiliza como gratuito. INFEASIBLE M2 exige mejorar estrictamente el costo estructural del incumbente en un banco finito y no certifica optimalidad global.\n')
    manifest={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in OUT.iterdir() if p.is_file() and p.name!='manifest.json'}
    (OUT/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
if __name__=='__main__':main()

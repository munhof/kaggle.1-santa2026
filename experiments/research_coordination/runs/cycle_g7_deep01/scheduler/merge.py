"""Selective, bounded inter-engine MILP using verified complete checkpoint DAGs."""
import csv
import json
import sys
from collections import defaultdict
from itertools import combinations
from time import process_time

from runtime import RUN, Puzzle, ordered, recipes, rules, select_schedule, validate

def complementary(base,a,b):
    aa=a-base
    bb=b-base
    return bool(aa-bb and bb-aa and {v for v,*_ in aa}&{v for v,*_ in bb})

def signature(graph):
    return { (v,op,*sorted((a,b))) if op in '+*' else (v,op,a,b)
             for v,(op,a,b) in graph.items() }

def main():
    m=json.loads((RUN/'manifest.json').read_text())
    sys.path.insert(0,str(RUN.parent/'cycle_g6a_7wdnoib5'/'milp'))
    from run_g6_milp import solve_pool, to_pool, s4_compile
    p={r['id']:Puzzle.from_dict(r) for r in csv.DictReader(open(m['puzzles'])) if r['id'] in m['ids']}
    base={r['id']:json.loads(r['program']) for r in csv.DictReader(open(m['baseline'])) if r['id'] in p}
    out=RUN/'benchmarks'/'merge'
    out.mkdir()
    with (out/'metrics.jsonl').open('x') as log, (out/'scored.csv').open('x',newline='') as stream:
        writer=csv.writer(stream)
        writer.writerow(('id','program'))
        for pid in m['ids']:
            start=process_time()
            puzzle,code=p[pid],base[pid]
            incumbent=recipes(puzzle,code)
            live=ordered(puzzle.starting_values,puzzle.targets,incumbent)
            reference=signature({v:incumbent[v] for v in live})
            options=defaultdict(list)
            for path in sorted((RUN/'checkpoints').glob(pid+'_*.json')):
                state=json.loads(path.read_text())
                if len(state['best_program']) < len(code):
                    code=state['best_program']
                for key,raw in sorted(state['graphs'].items(),key=lambda x:(len(x[1]),x[0]))[:5]:
                    if len(raw)<=len(reference)+4:
                        options[state['engine']].append(signature(rules(puzzle,raw)))
            pairs=[(a,b) for e,f in combinations(options,2) for a in options[e] for b in options[f]
                   if complementary(reference,a,b)]
            if not pairs:
                print(json.dumps(dict(puzzle_id=pid,status='no_complementary_pair',cpu=process_time()-start)),file=log)
                continue
            union=reference|set.union(*(a|b for a,b in pairs))
            graph,info=solve_pool(puzzle,to_pool(union),len(code)-1,2)
            saved=0
            if graph is not None:
                winner,stats=select_schedule(puzzle,code,graph)
                if len(winner)==len(code) and len(graph)<len(code):
                    try:
                        alt,_=s4_compile(puzzle,graph,code,cpu_budget=.5)
                        validate(puzzle,alt)
                        if len(alt)<len(winner):winner=alt
                    except (ValueError,RuntimeError,IndexError,KeyError):
                        pass
                validate(puzzle,winner)
                saved=len(code)-len(winner)
                if saved:
                    writer.writerow((pid,json.dumps(winner,separators=(',',':'))))
            print(json.dumps(dict(puzzle_id=pid,pairs=len(pairs),pool_rules=len(union),
                saved=saved,cpu=process_time()-start,dag=(sorted((v,*r) for v,r in graph.items()) if graph else None),**info)),file=log)
if __name__=='__main__':
    main()

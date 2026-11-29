"""Aggregate committed search traces without interpolating future discoveries."""
import csv
import json
from collections import Counter
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

RUN=Path(__file__).resolve().parent.parent

def main():
    data=[json.loads(p.read_text()) for p in sorted((RUN/'checkpoints').glob('*.json'))]
    rows=[]
    with (RUN/'events.jsonl').open('x') as out:
        for state in data:
            for event in state['events']:
                print(json.dumps(event,separators=(',',':')),file=out)
            for x in state['trace']:
                rows.append(dict(puzzle_id=state['puzzle_id'],engine=state['engine'],**x))
    fields=[k for k in rows[0] if k!='engine_metrics']
    with (RUN/'benchmarks'/'curves.csv').open('x',newline='') as out:
        writer=csv.DictWriter(out,fieldnames=fields,extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)
    m=json.loads((RUN/'manifest.json').read_text())
    fig,axes=plt.subplots(3,2,figsize=(11,10),layout='constrained')
    specs=[('best_physical','Longitud física','sum'),('best_dag','Productores del DAG','sum'),
           ('unique','DAG distintos por par, sumados','sum'),('gain','Ahorro físico','sum'),
           ('rss_kib','Pico RSS (MiB)','max'),('states','Trabajo por motor (unidades propias)','sum')]
    summary={}
    for engine in sorted({s['engine'] for s in data}):
        group=[s for s in data if s['engine']==engine]
        times=sorted({0.,*(r['cpu'] for s in group for r in s['trace'])})
        vectors={key:[] for key,label,op in specs}
        for t in times:
            for key,label,op in specs:
                vals=[]
                for s in group:
                    trace=s['trace']
                    row=next((x for x in reversed(trace) if x['cpu']<=t),{})
                    feat=m['features'][s['puzzle_id']]
                    if key=='gain':
                        val=feat['physical_len']-row.get('best_physical',feat['physical_len'])
                    else:
                        val=row.get(key,{'best_dag':feat['dag_nodes'],'best_physical':feat['physical_len']}.get(key,0))
                    vals.append(val)
                vectors[key].append(sum(vals) if op=='sum' else max(vals)/1024)
        for ax,(key,label,op) in zip(axes.flat,specs):
            ax.step(times,vectors[key],where='post',label=engine)
            ax.set_title(label)
            ax.set_xlabel('CPU acumulada por par (s)')
            ax.grid(alpha=.2)
        summary[engine]=dict(pairs=len(group),search_cpu=sum(s['cpu_seconds'] for s in group),
             overhead_cpu=sum(s['overhead_cpu'] for s in group),states=sum(s['states'] for s in group),
             unique=sum(len(s['graphs']) for s in group),statuses=dict(Counter(s['status'] for s in group)),
             rss_kib=max(r['rss_kib'] for s in group for r in s['trace']),saved=vectors['gain'][-1])
    axes[0,0].legend()
    fig.savefig(RUN/'benchmarks'/'curves.png',dpi=150)
    (RUN/'summary.json').write_text(json.dumps(summary,indent=2))

if __name__=='__main__':
    main()

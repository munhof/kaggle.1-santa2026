"""Aggregate the frozen campaign after both replays finish, from repository root."""
import hashlib
import json
import statistics
from pathlib import Path

ROOT = Path('experiments/competitive_solver')
OUT = ROOT/'runs/campaign_v3'


def read(path):
    return json.loads((OUT/path).read_text())


def main():
    e0 = read('validator/e0.json')
    e1 = read('construction/summary.json')
    trials = read('benchmarks/search_summary.json')
    final = read('validator/final.json')
    results = {}
    for split in ('practice', 'scored'):
        comparisons = final[split]['comparisons'].values()
        gaps = [v['candidate'] - v['incumbent'] for v in comparisons]
        ratios = [v['candidate'] / v['incumbent'] for v in comparisons]
        results[split] = dict(count=len(gaps), total_gap=sum(gaps), best_gap=min(gaps),
            median_gap=statistics.median(gaps), best_ratio=min(ratios),
            median_ratio=statistics.median(ratios), equal=gaps.count(0), wins=sum(v<0 for v in gaps),
            saved=sum(final[split]['improvements'].values()))
    cpu = {'audit':e0['cpu_seconds'],'construction':e1['cpu_seconds'],'validation':final['cpu_seconds']}
    for r in trials:
        cpu[r['group']]=cpu.get(r['group'],0)+r['cpu']
    summary = dict(results=results,cpu_seconds=cpu, measured_cpu=sum(cpu.values()))
    (OUT/'summary.json').write_text(json.dumps(summary,indent=2))
    s=results['scored']
    lines=['# Competitive Solver v3', '',
        f"En {s['count']} puzzles scored, el mejor programa independiente por puzzle ahorró {s['saved']} instrucciones aceptadas. Ratio mínimo {s['best_ratio']:.3f}, mediano {s['median_ratio']:.3f}. Gap mediano {s['median_gap']}, gap agregado {s['total_gap']}. Empates {s['equal']}, victorias {s['wins']}.",
        '', '## Constructores independientes', '', '|Constructor|Práctica válidos/200|Gap mediano|Scored válidos/15|Gap mediano|','|---|---:|---:|---:|---:|']
    for k,a in e1.items():
        if k.startswith('practice/'):
            name=k.split('/')[1]
            b=e1['scored/'+name]
            lines.append(f"|{name}|{a['valid']}|{a['median_gap']}|{b['valid']}|{b['median_gap']}|")
    lines+=['','## Comparaciones por puzzle','', '|Etapa|Puzzle|Política|Registros integrados|Tope reinicios|Válidos|Mejor|CPU s|','|---|---|---|---|---:|---:|---:|---:|']
    for r in trials:
        lines.append(f"|{r['group']}|{r['id']}|{r['policy']}|{r['physical']}|{r['max_attempts']}|{r['valid']}|{r['best']}|{r['cpu']:.3f}|")
    lines+=['','Los topes de CPU son comunes por comparación. Los tiempos efectivos varían por terminación anticipada. E4 cubre dos puzzles tiny. Los intentos y las curvas de progreso están en attempts.jsonl por etapa. El conteo spill_count identifica rematerializaciones de valores expulsados.','',f"CPU medida por etapas {sum(cpu.values()):.2f} s. Incluye construcción y validación. El tiempo administrativo y las pruebas unitarias quedan fuera de esta suma."]
    (OUT/'report.md').write_text('\n'.join(lines)+'\n')


if __name__=='__main__':
    main()

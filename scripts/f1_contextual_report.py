"""Informe derivado de los artefactos persistidos del piloto F1."""
import json
from collections import Counter


def report(folder):
    def rows(name):
        with (folder/(name+'.jsonl')).open() as f:
            return [json.loads(line) for line in f]
    s=json.loads((folder/'summary.json').read_text())
    m=json.loads((folder/'manifest.json').read_text())
    cuts={r['region']:r for r in rows('regions')}
    external=rows('external_values')
    contracts={r['contract']:r for r in rows('contracts')}
    statuses=rows('bfs_results')
    outcomes=Counter(r['status'] for r in statuses)
    possible=sum(len(r['external']) for r in external if r['physical'])
    tight=sum(len(set(c['outputs'])-set(c['inputs']))==c['original'] for c in contracts.values())
    raw=sum(bool(set(x['registers'])-{None}-set(cuts[x['region']]['inputs'])) for x in external)
    modes=('Random','Guided')
    a=s['arms']
    best=a['combined']
    lines=[
        '# F1 físico sobre las regiones certificadas de R2','',
        f"En los 20 receptores, {s['improved_unique']} de {len(contracts)} contratos extendidos distintos "
        f"admitieron una construcción más corta. El mejor resultado por ID sumó {best['total']} instrucciones "
        f"en 200 programas verificados por replay. El ahorro fue {best['saved']} "
        f"({100*best['saved']/31656:.3f} %).",'',
        '## Fronteras y control histórico','',
        f"Se recuperaron {len(cuts)}/317 regiones por hash de puzzle y posiciones. Se contrastaron los contratos "
        "con el programa congelado y los certificados BFS con las líneas originales del archivo de eventos. "
        "El manifiesto fija los hashes de los datos, de la cartera y de los módulos utilizados. "
        "Las regiones conservan los índices de instrucciones, entradas, salidas, usos externos y objetivos transitorios.",'',
        f"En {raw} regiones había un valor extra en el registro de entrada de la primera operación seleccionada. "
        f"Se demostró una frontera física en {s['physical']}, de las cuales {s['with_external']} tenían al menos "
        f"un externo elegible y {s['physical']-s['with_external']} carecían de él. Se contaron {possible} parejas "
        f"región–valor elegibles, deduplicando registros con el mismo contenido. Ambos brazos cubrieron en conjunto "
        f"{100*len(contracts)/possible:.1f} % de esas parejas." if possible else "No hubo parejas elegibles.",'',
        f"De los {s['noncontiguous']} cortes intercalados, {s['noncontiguous_proved']} admitieron agrupar la región "
        "en la primera posición manteniendo todas las operaciones externas en su orden, con replay completo y sin "
        "instrucciones adicionales. La asignación sólo sobrescribe copias redundantes o valores sin usos posteriores. "
        "El resto quedó pendiente de otra frontera o de F1 lógico. Las posiciones de registros y los objetivos ya "
        "cubiertos en la frontera se guardaron en external_values.jsonl.",'',
        '## Comparación con presupuesto idéntico','',
        '| Brazo | Contratos | Óptimos sin reducción | Mejoras locales | Inconclusos | Estados expandidos | CPU BFS (s) | CPU ordenación (s) | Total físico |',
        '|---|---:|---:|---:|---:|---:|---:|---:|---:|',
        f"| F0 histórico | {len(cuts)} | {len(cuts)} | 0 | 0 | — | — | — | 31656 |"]
    for mode in modes:
        arm=a[mode]
        counts=arm['outcomes']
        lines.append(f"| F1-{mode} | {arm['contracts']} | {counts.get('OPTIMAL',0)} | {counts.get('IMPROVED',0)} | "
                     f"{counts.get('TIMEOUT',0)} | {arm['expanded']} | {arm['bfs_cpu']:.5f} | "
                     f"{s['ranking_cpu'][mode]:.5f} | {arm['total']} |")
    lines+=['',f"Hubo {sum(a[k]['contracts'] for k in modes)-len(contracts)} contratos compartidos entre brazos. "
            f"La cota de una instrucción por salida faltante ya igualaba el costo original en {tight}/{len(contracts)} "
            "contratos distintos. Para los demás, BFS exploró por capas con aritmética positiva, divisiones exactas, "
            "value_limit del receptor y profundidad estrictamente inferior al testigo original. "
            "OPTIMAL certifica el mínimo para ese conjunto de entradas. TIMEOUT deja la pregunta abierta. "
            f"Contratos inválidos: {outcomes['INVALID']}.",'',
            '## Tamaño de las regiones','',
            '| Operaciones | Regiones F0 | Ensayos R / G | Mejoras R / G |',
            '|---|---:|---:|---:|']
    for k,d in s['by_size'].items():
        lines.append(f"| {k} | {d['regions']} | {sum(d['Random'].values())} / {sum(d['Guided'].values())} | "
                     f"{d['Random'].get('IMPROVED',0)} / {d['Guided'].get('IMPROVED',0)} |")
    lines+=['','## Conversión física y costo','',
            f"Hubo {s['improved_regions']} regiones con una construcción local más corta. "
            f"Se enviaron {s['improved_unique']} contratos distintos a la etapa de inserción. "
            f"Se obtuvieron {s['valid_schedules']} compilaciones válidas S0/S1/S3 y {best['improved']} puzzles "
            "con ahorro físico. " + (f"Conversión {s['converted_unique']}/{s['improved_unique']}." if s['improved_unique']
            else 'La proporción de conversión y la CPU por instrucción ahorrada quedan indefinidas por denominador cero.'),'',
            "Cada reemplazo debe conservar las salidas consumidas fuera del corte y los objetivos transitorios. "
            "El testigo físico conserva el prefijo y usa registros ya presentes. El selector compara la cartera de "
            "origen con las tres planificaciones sobre productores alcanzables. También se retiene el testigo directo "
            "si mejora estrictamente el original y empata o supera al selector. La diferencia entre longitudes "
            "directa y replanificada permite auditar la procedencia de la mejora.",'',
            f"CPU del proceso hasta la exportación y el replay de las tres carteras: {s['cpu_total']:.4f} s. "
            f"CPU de inserción, planificación y validación de candidatos: {s['compile_cpu']:.4f} s. "
            "La escritura del informe queda fuera de ese tiempo. Los presupuestos de búsqueda son máximos, "
            "medidos con process_time y comprobados entre expansiones. La compilación posterior a ambos brazos "
            "se deduplica por región y valor.",'']
    if s['top_values']:
        lines+=['| Puzzle | Externo | Ahorro local | Ahorro físico |','|---|---:|---:|---:|']
        for r in s['top_values']:
            lines.append(f"| {r['puzzle']} | {r['c']} | {r['local_saved']} | {r['physical_saved']} |")
    else:
        lines+=['Ningún valor adicional obtuvo ahorro. Ambas políticas empataron en calidad física y local. '
                'Los rechazos se produjeron en la búsqueda local y en la prueba de frontera. '
                'Las seis variantes de compilación de experimentos previos quedan fuera de este ensayo.']
    lines+=['','## Receptores','',
            '| Puzzle | Original | Aleatoria | Dirigida | Combinada |','|---|---:|---:|---:|---:|']
    for r in s['per_puzzle']:
        lines.append(f"| {r['puzzle']} | {r['original']} | {r['Random']} | {r['Guided']} | {r['combined']} |")
    lines+=['','## Fronteras pendientes','']
    for r in external:
        if not r['physical']:
            lines.append(f"- {r['puzzle']} {list(cuts[r['region']]['nodes'])}. {r['reason']}.")
    lines+=['','## Interpretación y reproducción','']
    if s['improved_unique']==0:
        lines.append('**C — Ampliar regiones.** El piloto se concentra en regiones de tres operaciones y carece '
                     'de observaciones de seis a ocho. Para el siguiente ensayo, seleccionar regiones de seis a ocho '
                     'con frontera física probada y con más productores que salidas faltantes. Certificar primero F0, '
                     'luego comparar los mismos dos brazos F1. El piloto deja abiertas tanto las parejas no seleccionadas '
                     'como la utilidad de dos entradas o de reemplazos simultáneos.')
    else:
        lines.append('Los resultados por receptor permiten evaluar el rendimiento marginal de ampliar la muestra F1.')
    opt=m['parameters']
    lines+=['','Desde la raíz del repositorio, ejecutar','',
            '```bash',f"python -m scripts.f1_contextual_pilot --seed {opt['seed']} --values {opt['values']} "
            f"--seconds {opt['seconds']} --cap {opt['cap']}",'python -m unittest discover -s tests','```','',
            "Cada ejecución crea un directorio nuevo. Se ordenan los valores físicos por entero antes de la permutación "
            "determinista por región. La ordenación dirigida prioriza coincidencia con una salida, salidas alcanzables "
            "en un paso usando el externo, coincidencia con un productor interno, distancia y máximo común divisor. "
            "La ordenación afecta únicamente a la selección de entradas. El mismo BFS de R2 determina la optimalidad.",'']
    with (folder/'report.md').open('x') as f:
        f.write('\n'.join(lines))

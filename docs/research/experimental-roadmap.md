# Plan experimental

## Pregunta y controles

¿Aporta más reutilizar la forma de una receta que generar directamente operaciones nuevas con los mismos operandos y tiempo? La segunda pregunta es dónde conviene gastar el tiempo restante. Estos ensayos son propuestas. Durante la auditoría sólo se leyeron resultados, se reprodujeron carteras de práctica y se calcularon estadísticas descriptivas.

**Congelación.** Control histórico H en `reports/cross_puzzle_segments_practice_b6fztq3q/portfolio.csv` (32.793). Control fuerte F en `reports/shared_factors_practice/portfolio.csv` (31.830, SHA-256 `c701d38c393cc1e1eb9cfecbaafb8b160d124aa95c585674051edd9d3d58dd5e`). F domina débilmente a H en cada ID. Puesto que son archivos locales ignorados, registrar hashes antes del piloto. Si faltan, recuperar la copia congelada. Para R1, usar sólo donantes locales de práctica E1–E4 de los IDs de entrenamiento. Esta decisión hace medible el efecto del patrón y evita releer programas puntuables. El control exacto con estos mismos donantes se mide de nuevo: la corrida histórica usó fuentes adicionales.

**Selección fija.** Dentro de cada valor de `family` en `practice_puzzles.csv`, ordenar IDs por SHA-256 de la cadena UTF-8 `santa-r1-v1/` seguida del ID. Tomar los primeros cuatro para calibración (20 IDs), los cuatro siguientes para evaluación reservada (20) y el resto como banco de donantes. Fijar parámetros al cerrar calibración. El mismo ID receptor queda excluido de todo banco. Para el ensayo posterior en los 200, usar cinco pliegues por posición módulo 5 dentro de cada familia, donando sólo desde los otros cuatro. Informar el cambio de banco al comparar escalas. Las tres victorias históricas de pares son casos explicativos aparte del criterio de avance.

**Unidad de comparación.** Por ID y brazo guardar longitud inicial, mejor longitud física antes/después del mismo pulido, testigos, nodos de cierre, CPU de un hilo, RSS pico, intentos únicos, estado de terminación, semilla y versión/hash de cada entrada y script (incluidos los no versionados). Usar temporizador de CPU por brazo e informar también tiempo de pared incluyendo construcción de índices, compilación, A4 y replay. Registrar amortización del índice aparte. Guardar copias de salida en un directorio local nuevo. Reproducir cada candidato aceptado con `validate`. Para una cartera completa ejecutar `verify` sobre el CSV exportado; para pilotos comprobar el conjunto exacto de IDs del lote o completar los demás con F y verificar los 200.

**Lectura de resultados.** Informar ahorros apareados por ID, pérdidas del candidato crudo, empates, ganadores, fracción sin candidato, mediana y total de pasos ahorrados, p95 de CPU y pasos/hora. El incumbent participa siempre en el resultado conservado. Comparar también los brazos con igual número de intentos como sensibilidad al coste por intento. Para búsquedas aleatorias usar semillas 11, 23 y 37 y publicar dispersión por semilla, sin sumar tres veces el ahorro del mismo ID. Umbrales siguientes son reglas propuestas de inversión, no predicciones ni pruebas estadísticas. Un resultado negativo cierra ese presupuesto y vecindario.

## Corto plazo

### E0. Reproducir el embudo y validar la instrumentación

Dependencias: reportes del traspaso y adaptador de observación aislado. En sintético usar hojas ausentes, un ciclo creado al importar productor, diferencia nula, división inexacta, nodo fuera de rango y un valor leído por el sufijo. Forzar agotamiento del asignador con un orden cuya frontera supere 48 valores requeridos por lecturas posteriores. Agregar un caso con meta temporal que se sobrescribe. Comprobar que cada primer fallo cae en la clase prevista. En las parejas exactas clasificar raíz ausente, receta idéntica y hoja sin productor antes del recorte; distinguir pares generados, compatibles, únicos y acíclicos. Comparar con el camino exacto sin instrumentar en el mismo lote. Medir sobrecarga y reconstruir conteos por suma. Presupuesto inicial de 30 min y 1 GiB, un hilo. Si cambian los ganadores o el orden de propuestas, corregir la observación antes de atribuir causas.

Lectura reproducible desde la raíz; estos comandos consultan artefactos guardados:

```bash
python validate_submission.py reports/shared_factors_practice/portfolio.csv --puzzles practice_puzzles.csv
sha256sum reports/public_frontier_128182/submission.csv reports/scored_cross_puzzle_3k3z4pv0/final.csv
python - <<'PY'
import csv
import json
from collections import Counter
from pathlib import Path
from itertools import product
from elf_calculator.constructors.elf_baselines import Puzzle

for path in (Path("reports/scored_cross_puzzle_3k3z4pv0/segment_detail.csv"),
             Path("reports/cross_puzzle_segments_practice_b6fztq3q/comparison.csv")):
    with path.open() as f:
        stats = [json.loads(row["search_stats"]) for row in csv.DictReader(f)]
    for key in stats[0]:
        counts = [s[key] for s in stats]
        print(path.parent.name, key, sum(counts), sum(n > 0 for n in counts), max(counts))

totals = Counter()
with open("practice_puzzles.csv") as f:
    for puzzle in map(Puzzle.from_dict, csv.DictReader(f)):
        seeds = set(puzzle.starting_values)
        pending = set(puzzle.targets) - seeds
        reachable = set()
        for a, b in product(seeds, repeat=2):
            values = [a+b, a-b, a*b]
            if a % b == 0:
                values.append(a//b)
            reachable.update(v for v in values if 1 <= v <= puzzle.value_limit)
        totals["con pendientes"] += bool(pending)
        totals["requieren primer auxiliar"] += bool(pending and pending.isdisjoint(reachable))
print(totals)
PY
```

### E1. R1 con una hoja libre

Hipótesis: una operación recurrente que cambia de ancla puede pagar la adaptación en un receptor donde el cruce exacto fracasa. Dependencias: E0, recetas, cierre y compilador existentes. Sintéticos: la traslación parcial y la división inexacta del informe, una escala con multiplicador fijo y un receptor cuyo límite excluye el producto donante. Exigir coincidencia exacta de salidas y clasificación de rechazos.

En el piloto extraer fragmentos de 2–4 nodos, un hueco inicialmente, semillas más diez anclas por frecuencia en conos (desempate numérico), adaptadores de cero o un paso. Enumerar identidad, traslación parcial y escalamiento por 2 o 3, y después a=2,3 con b en {−2,−1,1,2}. Verificar cada instancia; probar adaptador de dos pasos como ablación posterior. Brazos: transferencia exacta, plantillas instanciadas y enumeración de operaciones nuevas sin plantilla con los mismos anclajes y número máximo de nodos. En todos permitir la misma compilación. Medir enlaces nuevos, cierres acíclicos, coste del adaptador, ahorro respecto a F y mejora marginal sobre el mejor control por ID. Separar resultados sobre H.

Asignar 10 s CPU/ID/brazo y 512 MiB como punto de partida, más construcción del índice medida aparte. Continuar si hay al menos dos IDs reservados con mejora estricta adicional sobre ambos controles y ahorro total positivo frente al mejor control por ID. Si no se produce ningún cierre más corto en el lote reservado, detener la ampliación de plantillas y revisar A/B/D. Riesgo: recuperar sólo constantes pequeñas o duplicar recetas ya enumeradas.

### E6a. R6 para medir oportunidad

Dependencias: F y trazas, sin solver. Hipótesis: dos IDs con el mismo gap difieren en capacidad de compartir o reparar. Calcular LB por metas, primera capa completa y crecimiento máximo; medir frecuencia de refuerzo y coste. Validar toda cota contra enumeración exhaustiva en sintéticos con semillas {1,2} o {2,3}, límite 12 y subconjuntos de hasta tres metas. Un único LB mayor que el óptimo invalida la fórmula o la implementación. Para todo lo abierto guardar los rasgos de la sección 10 del informe. Presupuesto orientativo 1 s/ID y 256 MiB, detener capas si no caben completas y conservar sólo certificados terminados.

Tras E1/E2/E4 medir en calibración ahorro/CPU por familia y por tercil de fracción de auxiliares (si no hay datos, usar media de la familia). En evaluación, comparar ranking por tasa, gap solo y permutación con semilla 11. Reservar 20% de asignaciones a IDs uniformes y simular el mismo presupuesto de la mitad del tiempo de búsqueda exhaustiva del lote, cargando el coste de calcular rasgos. Éxito: mayor ahorro acumulado que ambos controles a ese corte, confirmado en más de una semilla de ejecución. Si el ranking sólo anticipa mejoras en calibración, conservar las cotas y retirar el ranking. Los históricos de otra cartera sirven para orientar rasgos, nunca como etiquetas del conjunto reservado.

## Mediano plazo

### E2. R2 sobre ventanas de 4 a 8 instrucciones

Hipótesis: reutilizar un valor residente o cambiar dos operaciones a la vez puede acortar una ventana donde fallan A4/nested. Dependencias: contrato de ventana y replay. Sintético positivo con semillas 2,3 y metas 5,10: formar 5=2+3, 6=3+3, 8=6+2, 10=8+2; reemplazo 5=2+3, 10=5+5. Añadir sufijo que lea 8 para rechazar ese reemplazo, y otro con meta temporal ya cubierta en el prefijo para permitir borrarla.

Por ID y ancho 4,5,6,7,8 tomar, si existen, una ventana con menor número de salidas vivas (desempate por mayor cadena exclusiva y menor offset) y otra uniforme con semilla 11. Comparar control original con pos/A4/nested frente a enumeración con poda sobre el original y mismo pulido final. Ensayar 1.000, 10.000 y 50.000 expansiones; frenar también a 2 s/ventana y 512 MiB. En una submuestra probar SMT con el mismo tiempo para resolver “a lo sumo L−1” y luego reducir L según el testigo. Guardar máscaras, nodos/s, cuota agotada, longitud y ahorro/CPU por ancho. Declarar localmente óptima sólo con búsqueda completa o UNSAT en dominio íntegro. Éxito: al menos un reemplazo adicional verificado en dos IDs reservados. Abandonar ese dominio si ningún reemplazo adicional llega al replay; si domina el timeout, reducir primero la frontera viva o el ancho. Riesgo: canonizar un registro observable o perder objetivos transitorios.

### E4. R4 con 3–5 metas

Hipótesis: el coste fijo de un centro puede amortizarse sólo a partir de la tercera meta. Dependencias: E0, `inverse`, cierre y compilador. Recuperar el sintético {29,31,33} del informe y variantes con el centro ya vivo y con el centro por encima del límite. Por ID seleccionar hasta cuatro grupos por tamaño usando, por mitades, mayor intersección de conos y mayor cantidad de residuos compartidos; desempatar por tupla numérica. Considerar hasta diez anclas, residuos de −3 a 3 y 32 centros por grupo. Generar diferencias, medias enteras, MCD, cocientes exactos, múltiplos, potencias y checkpoints superiores con corrección; ordenar por reducción estimada de la unión de ramas exclusivas. Comparar reparaciones individuales sucesivas, pares y grupo completo con igual tiempo total y banco de anclas. Medir ahorro imputable al grupo, soportes realmente usados, nodos reactivados, máximo vivo y recomputaciones. Presupuesto inicial 10 s/ID/brazo, 512 MiB. Continuar ante ahorro sobre el mejor control en dos IDs reservados. Detener si los cierres sólo vencen a la suma ficticia de costes individuales o si la compilación consume toda la ventaja. Riesgo: contar un auxiliar requerido fuera del grupo como retirado.

### E3. R3 con reglas locales

Hipótesis: factorizar o cancelar descubre al menos una derivación ausente del banco de recetas. Dependencias: E2 para conservar el contrato, extractor de cierre conjunto. Sintéticos: ab+ac con productos exclusivos y con ambos requeridos después; (a+b)−b con a+b como meta única; distribución cuyo producto intermedio excede el límite. Comparar R2 y el posprocesador actual con una y dos rondas de reglas en las mismas ventanas de E2 y con idéntico tiempo. Límite propuesto 200 alternativas/ventana, 1 s/ventana y 256 MiB. Medir coincidencias, reglas encadenadas útiles, duplicados semánticos, DAG y código. Continuar con reglas que ganen pasos adicionales en evaluación reservada. Si toda mejora ya la obtiene el control y las derivaciones nuevas no reducen cierres, archivar. Riesgo: un árbol barato que pierde subexpresiones compartidas.

## Largo plazo

### E5. R5 con destrucción y reparación

Hipótesis: algunos conos nuevos necesitan una transición neutral o más larga para que un segundo movimiento abarate el programa. Dependencias: al menos un reparador de E1/E4 que genere firmas distintas, compilador y banco de `practice_plateau`. En sintético de búsqueda fijar transiciones de longitud 100→102→95 y verificar política, conservación del mejor y terminación aun con ciclos. En práctica usar un diseño factorial 2×2: mutación regional existente frente a corte de 2–4 productores con consumidores comunes, cada una con descenso estricto o banco de ocho firmas a mejor+2. Mismos padres iniciales, semillas, A4 final y tiempo por brazo. Medir ahorro marginal, número de firmas, trayectorias ganadoras con pasos no descendentes, ciclos y rendimiento por reinicio. Límite inicial de 10 s CPU o 500 propuestas por ID, brazo y semilla; 1 GiB. Continuar si el mejor brazo nuevo supera el mejor control en ahorro total reservado en dos de tres semillas, y trazar la ruta cuando se atribuya a exploración no voraz. Abandonar la tolerancia si sólo incrementa el número de firmas sin ahorro marginal. Riesgo: confundir más evaluaciones del reparador con el efecto de aceptar empeoramientos.

### Extensiones condicionadas

- **R2 exacta y extracción R3.** Sólo para ventanas que hoy agotan presupuesto pero tienen testigos conocidos con búsqueda ampliada. Probar SMT frente a enumeración y, si E3 demuestra valor de encadenar reglas, biblioteca de e-graphs aislada frente a dos rondas manuales. Presupuesto exploratorio 10 s/ventana y 1 GiB. Exigir más testigos o certificados por hora; retirar la extensión si aumenta el coste sin ventaja.
- **Escala de práctica.** Repetir sólo los brazos que pasen su criterio en los 200 IDs, cinco pliegues y parámetros congelados. Reproducir las 200 filas, desglosar por familia, documentar candidatos rechazados y replicar ganadores desde el manifiesto. Los tiempos anteriores son topes de diseño por unidad, no tiempos medidos. Por ejemplo, 200 IDs × 3 brazos × 10 s son hasta 100 min CPU sin índice ni pulido adicional. El rango real de memoria depende del tamaño de la frontera y del solver; registrar RSS y estados truncados. Una evaluación puntuable o un envío requieren una decisión posterior del responsable.

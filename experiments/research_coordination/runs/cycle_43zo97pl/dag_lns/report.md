# DAG-LNS con reparación de un auxiliar compartido

En calibration20, los mejores resultados por ID ahorraron **7 instrucciones en 6 puzzles**. D4 aportó 6 instrucciones en 5 puzzles y el control D1–D3 aportó una instrucción en otro puzzle. Los 97 IDs puntuables elegibles terminaron sin mejoras. La cartera de referencia para el ensayo fue de 31366 instrucciones en práctica. Sus 20 IDs seleccionados pasaron de 2653 a 2646. El subconjunto puntuable elegible quedó en 12372.

## Diseño

D4 elige un auxiliar no objetivo con al menos dos consumidores distintos. Se calcula la clausura de todos los objetivos tomando transitoriamente el auxiliar como semilla. Los productores que dejan de hacer falta forman la región que se puede reemplazar. Se conserva el auxiliar como salida obligatoria y se reparan sus dependencias con la búsqueda inversa del motor C++. Sus descendientes quedan fuera del diccionario inicial de la reparación, ya que servirían como anclas cíclicas. Los productores que permanecen aguas abajo se conservan. Una clausura posterior comprueba dependencias, ciclos y aritmética con las semillas reales.

El brazo D1–D3 conserva los movimientos previos del motor. El brazo D4 prueba sólo la región alrededor de un auxiliar. Ambos reciben el mismo programa congelado y alternan el orden de ejecución entre puzzles. Cada uno dispone de 0,95 s de CPU del motor C++ por puzzle, más la compilación y el replay. Los contadores de CPU del estudio suman los tiempos de usuario y sistema del proceso Python y de sus hijos. El máximo RSS toma el pico más alto observado entre esos procesos. Se usó un solo ejecutor, sin reinicios penalizados y con semilla 42.

Cada DAG emitido se compila con S0/S1/S3 mediante el selector existente y se verifica el programa físico. El CSV conserva únicamente reemplazos que pasan replay y mejoran estrictamente el programa congelado. Los registros JSONL guardan los DAG emitidos y el resultado de cada estrategia. El manifiesto de elegibilidad adjunto excluyó los tres IDs del universo S1 cuyo programa de referencia tiene procedencia de filtración.

## Resultados

| Muestra | Brazo | IDs | Regiones probadas | DAG emitidos | IDs mejorados | Ahorro | CPU (s) |
|---|---|---:|---:|---:|---:|---:|---:|
| calibration20 | D1–D3 | 20 | 680 | 8 | 1 | 1 | 14,9352 |
| calibration20 | D4 | 20 | 154 | 6 | 5 | 6 | 0,7262 |
| S1 elegible | D1–D3 | 97 | 5409 | 0 | 0 | 0 | 81,7935 |
| S1 elegible | D4 | 97 | 628 | 0 | 0 | 0 | 2,5444 |

| ID | Brazo | Base | Mejor programa | Ahorro |
|---|---|---:|---:|---:|
| practice_0005 | D4 | 197 | 196 | 1 |
| practice_0116 | D1–D3 | 59 | 58 | 1 |
| practice_0076 | D4 | 290 | 289 | 1 |
| practice_0078 | D4 | 240 | 239 | 1 |
| practice_0016 | D4 | 196 | 194 | 2 |
| practice_0158 | D4 | 198 | 197 | 1 |

CPU total de la ejecución 100,1006 s. Práctica consumió 15,6847 s y el subconjunto puntuable 84,4159 s, incluida la preparación y el replay. El máximo RSS observado fue 28708 KiB. El cierre C++ registró cero rechazos por ciclo, aritmética o dependencias faltantes. Los filtros del motor limitan qué regiones y reparaciones llegan a compilarse. La ausencia de candidatos emitidos en puntuables localiza el límite observado antes del selector físico. D4 requiere al menos dos productores eliminables y una reparación estrictamente más pequeña. En consecuencia, las alternativas de tamaño igual que podrían habilitar otros cambios quedan fuera de esta búsqueda.

## Reproducción

Desde la raíz del repositorio, aplicar el parche a una copia y ejecutar las dos pruebas sintéticas. La primera falla con el motor anterior porque el nuevo vecindario no emite ningún candidato. Con el parche, baja de cinco a cuatro instrucciones y conserva los dos consumidores del auxiliar. La segunda comprueba que los descendientes de un auxiliar no pueden funcionar como anclas de su reparación.

```bash
agent=experiments/research_coordination/runs/cycle_43zo97pl/dag_lns
patch --output="$agent/dag_lns_d4.cpp" cpp/dag_lns.cpp "$agent/dag_lns_d4.patch"
g++ -O3 -std=c++20 -o "$agent/dag_lns" "$agent/dag_lns_d4.cpp"
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python -m unittest discover -s "$agent" -p test_auxiliary.py -v
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python "$agent/benchmark.py" --out "$agent/reproduction"
```

La primera corrida de práctica quedó parcial y se conserva aparte. Los resultados de las tablas proceden íntegramente de la corrida definitiva con el manifiesto elegible.

## Siguiente ciclo

Priorizar D4 como pasada de bajo costo en práctica y medir su aporte marginal sobre los programas que sobrevivan a la combinación. Para el subconjunto puntuable, probar reparaciones conjuntas alrededor de dos auxiliares o usar DAG alternativos como semillas antes de aumentar el presupuesto. El resultado observado corresponde a dos vecindarios sobre los incumbentes congelados.

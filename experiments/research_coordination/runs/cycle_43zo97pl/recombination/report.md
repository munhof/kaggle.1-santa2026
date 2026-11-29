# Recombinación exacta de productores aritméticos

**Práctica.** Se validaron 27 instrucciones de ahorro sobre calibration20. El mejor programa de un donante histórico o de su recompilación aporta 18. Las mezclas de productores aportan las 9 restantes. Reducen la muestra de 2653 a 2626 y la cartera de 31366 a 31339 al conservar el resto.

**Puntuables.** Los 97 IDs elegibles de S1 suman 12372 instrucciones. La recombinación certificó el mínimo del banco limitado para cada ID. La exportación contiene cero reemplazos. Los tres IDs excluidos por procedencia fueron scored_0223, scored_0287 y scored_0369.

## Modelo y alcance de la prueba

Cada regla válida \(r=(v,o,a,b)\) tiene una variable binaria \(x_r\). Se minimiza la suma de reglas seleccionadas. Para un valor \(v\) que no pertenece a las semillas, la suma \(y_v\) de sus recetas es a lo sumo uno y vale uno si el valor es objetivo. Si una receta usa un operando \(a\) distinto de una semilla, se exige \(x_r\le y_a\). Se agrupan las reglas con la misma dependencia para fortalecer la relajación.

Los arcos entre componentes fuertemente conexas ya son acíclicos. Dentro de cada componente se introducen rangos topológicos acotados y se impone el orden estricto del operando al resultado cuando se selecciona la receta correspondiente. Una hoja con semilla es gratuita. Este modelo describe el mínimo número de nodos de un DAG con un productor por valor en el conjunto finito seleccionado. La compilación S0/S1/S3 y el replay comprueban la validez con 48 registros.

Se inicia con el DAG más corto del banco, se prueban hasta seis vecindades de rama y cota con seis productores mutables del testigo y se entrega a HiGHS el banco completo seleccionado con un corte estrictamente menor al mejor testigo estructural vigente. Se conserva el mejor programa físico conocido como alternativa. Un estado óptimo certifica el costo estructural de la solución. Si el modelo con corte estricto es infactible, se certifica el testigo previo. Los resultados se comprueban por orden topológico y replay aritmético.

La práctica usa bancos del DAG-LNS multi-start local y los programas físicos de sus corridas. Para cada ID se retienen hasta diez DAG cortos y hasta diez elegidos por novedad de productores, además del grafo base y sus productores alternativos observados. La comparación con donantes incluye todos los programas físicos históricos de esos bancos y la compilación de los DAG individuales seleccionados cuando su costo puede producir una mejora. Puntuables usa solamente la base auditada de S1 y programas locales de shared_factors, backward, tail_cross y four_backward. El manifiesto enumera y firma cada entrada. Cada donante pertenece al mismo ID. Los archivos de fases posteriores con posible derivación de programas expuestos quedan fuera del banco.

## Métricas

| Cohorte | IDs | Testigos únicos por ID, sumados | DAG alternativos hallados | Mezclas compiladas | Certificados del banco | CPU s | RSS pico KiB | Ahorro físico | Ahorro incremental de mezcla |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Práctica | 20 | 1418 | 8 | 7 | 20 | 5.668 | 177060 | 27 | 9 |
| Puntuables elegibles | 97 | 381 | 0 | 0 | 97 | 5.135 | 177060 | 0 | 0 |

El pico RSS es el máximo acumulado del mismo proceso. La CPU incluye carga y verificación de insumos, enumeración, MILP, compilación y exportación. HiGHS usó un hilo. El presupuesto nominal fue 2 segundos por puzzle. Seis MILP de práctica encontraron una solución óptima bajo el corte. Los demás cortes fueron infactibles. No hubo errores ni cortes por tiempo en HiGHS.

### IDs mejorados en práctica

| ID | Base física | Mejor donante evaluado | Programa final | Ahorro físico | Ahorro incremental por mezcla |
|---|---:|---:|---:|---:|---:|
| practice_0005 | 197 | 197 | 195 | 2 | 2 |
| practice_0116 | 59 | 57 | 57 | 2 | 0 |
| practice_0057 | 225 | 224 | 224 | 1 | 0 |
| practice_0118 | 35 | 33 | 33 | 2 | 0 |
| practice_0099 | 118 | 117 | 117 | 1 | 0 |
| practice_0109 | 128 | 127 | 127 | 1 | 0 |
| practice_0030 | 130 | 130 | 129 | 1 | 1 |
| practice_0066 | 100 | 100 | 99 | 1 | 1 |
| practice_0042 | 153 | 151 | 150 | 3 | 1 |
| practice_0016 | 196 | 188 | 186 | 10 | 2 |
| practice_0143 | 138 | 137 | 136 | 2 | 1 |
| practice_0158 | 198 | 198 | 197 | 1 | 1 |

## Reproducción

Ejecutar desde la raíz. El entorno del piloto tenía SciPy 1.18.1 y NumPy 2.5.5 instalados de forma aislada en /tmp/santa-cycle43-milp. Las pruebas cubren recombinación estricta, dependencias compartidas, prevención de ciclos y fallback bajo agotamiento de rama y cota. La ejecución genera sólo filas con reemplazos válidos.

```bash
research_dir=experiments/research_coordination/runs/cycle_43zo97pl/recombination
PYTHONPATH="/tmp/santa-cycle43-milp:$research_dir:." OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
  python -B -m unittest discover -s "$research_dir" -p "test_*.py"
PYTHONPATH=/tmp/santa-cycle43-milp:. OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
  python -B "$research_dir/run.py" --output "$research_dir/replica_nueva"
```

Para el próximo ciclo, generar DAG cercanos y estructuralmente diversos sobre puntuables elegibles y evaluar cuánto añade la recombinación frente a cada banco por separado. Los donantes de puntuables de esta corrida ofrecían 381 testigos entre 97 puzzles. En práctica, los bancos más ricos dieron lugar a siete mezclas con ganancia física estricta.

Una segunda corrida reprodujo byte por byte ambos CSV. verification.json conserva los hashes del código y los resultados, además del replay de cada fila candidata.

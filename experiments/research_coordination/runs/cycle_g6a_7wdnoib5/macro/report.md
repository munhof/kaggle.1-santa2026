# G6-A A1 · Extracción de regiones grandes

Se congelaron **134 contratos de práctica** y **740 contratos puntuables elegibles**. La extracción leyó los programas de referencia y tomó el primer productor de cada valor mediante el extractor existente. Una segunda extracción reprodujo ambos bancos byte por byte.

## Contrato

Sean (I) las semillas originales, (T) las metas, (B) las metas seleccionadas y (A(U)) el conjunto de productores en la clausura transitiva de (U) desde (I). Cada contrato define

[
S=A(T\setminus B),\qquad R=A(T)\setminus S,\qquad O=B\setminus(S\cup I).
]

Cada regla de (S) tiene sus operandos en (S\cup I). Esto conserva el productor original de toda meta externa, sus dependencias y cualquier meta seleccionada usada por esta clausura. Tal meta seleccionada queda en el superviviente y se excluye de (O). Los productores originales muertos quedan fuera de (A(T)).

`survivor` y `removed` guardan las reglas de (S) y (R) en orden topológico. `incoming_edges` enumera las parejas únicas operando–consumidor del exterior hacia (R), incluidas aristas desde semillas. `incoming` registra sus operandos. `outgoing_edges` está vacía por clausura de (S). La sustitución satisface exactamente el requisito de cobertura pendiente (O) junto con todas las metas preservadas por (S).

`frontier` ofrece hasta ocho valores de (S) al sintetizador. Se reservan hasta cuatro plazas para entradas del corte. El orden de prioridad usa coincidencias exactas de una operación con las salidas a partir de valores conocidos, número de referencias desde la región y proximidad aritmética. Los valores frontera mantienen su productor y sus dependencias en el banco de recombinación. El MILP paga las reglas de la clausura seleccionada y la compilación física determina la disponibilidad en registros.

## Selección de bloques

Para cada tamaño objetivo de 2, 4, 8 y 12 se generan propuestas a partir de cuatro órdenes.

- Concentración de productores privados. Se priorizan metas con ancestros exclusivos.
- Conexiones del DAG. Cada meta actúa como centro y se ordenan vecinas por cantidad de ancestros compartidos.
- Dependencias multiplicativas. Se ponderan ancestros de multiplicación o división en común y máximo común divisor entre metas.
- Andamios de profundidad baja. Se toman ventanas en el orden de profundidad topológica de las metas.

El ranking evalúa salidas pendientes, productores retirados y nodos con más de una meta usuaria dentro de cada propuesta. Se guardan hasta dos bloques distintos por tamaño real. Para favorecer la ablación, el archivo presenta primero un representante por tamaño y después la segunda elección de estrategia distinta cuando existe. Los tamaños se truncan al número real de metas construidas y las semillas quedan fuera de la selección. La prioridad estructural es heurística. Cada contrato preserva las dependencias de manera exacta.

## Resultados

| Cohorte | Puzzles con región | Contratos | Con frontera | Productores retirados media / máximo | Supervivientes media | Hubs internos presentes | CPU (s) |
|---|---:|---:|---:|---:|---:|---:|---:|
| calibration20 | 20 / 20 | 134 | 128 | 33,0 / 101 | 121,1 | 103 | 0,167 |
| S1 elegible | 96 / 97 | 740 | 728 | 26,0 / 88 | 107,0 | 581 | 0,781 |

Los bloques principales de práctica tuvieron tamaños 2, 4, 8 y 12 en 39, 35, 31 y 28 contratos. El restante tiene 10 metas. En puntuables, hubo 191, 189, 182 y 171 en esos tamaños, más siete bloques menores por truncamiento. `scored_0887` tiene una sola meta y carece de región macro. Dos contratos puntuables conservan una meta del bloque por dependencia de una meta externa. Los contratos con frontera vacía forman un control de equivalencia entre brazos, identificable en el banco.

El recuento de hubs internos considera los valores retirados que operan en al menos dos productores retirados. La auditoría contrastó cada contrato con su programa incumbente, verificó las clausuras con recorrido independiente, repitió la aritmética exacta de las reglas y comprobó los hashes de ambas réplicas.

## Reproducción

Desde la raíz del repositorio, elegir un directorio de réplica nuevo.

```bash
macro_dir=experiments/research_coordination/runs/cycle_g6a_7wdnoib5/macro
PYTHONPATH=. python -B -m unittest discover -s "$macro_dir" -v
python -B -m unittest tests.test_dag tests.test_schedule_select tests.test_context_synthesis -v
PYTHONPATH=. python -B "$macro_dir/macro_regions.py" --output "$macro_dir/replica"
```

Pasaron cinco pruebas específicas y trece regresiones pertinentes. Los bancos incluyen todos los productores del DAG incumbente alcanzables por las metas y conservan la partición de cada propuesta. [Manifiesto](manifest.json) · [Conteos](summary.json) · [Verificación](verification.json)

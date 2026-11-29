# Bases compartidas y residuos aritméticos

La búsqueda detectó 150 sustituciones acíclicas de dos o más productores de objetivos. En todos esos DAG, la cantidad de productores alcanzables ya igualaba o excedía la longitud física del programa original. El control de residuos escalados tampoco encontró ahorros. La cartera de práctica validó 200/200 programas en 31 366 instrucciones. La cartera puntuable elegible validó 97/97 en 12 372 instrucciones.

| Muestra | IDs de búsqueda | Checkpoints con soporte | Parches acíclicos evaluados | Compilados | Ahorro | CPU del ensayo (s) | Pico RSS (KiB) |
|---|---:|---:|---:|---:|---:|---:|---:|
| calibration20 | 20 | 75 | 26 | 0 | 0 | 0,686 | 39 248 |
| S1 elegible | 97 | 610 | 124 | 0 | 0 | 3,220 | 39 248 |

Entre los puzzles cuyo mayor objetivo alcanzaba al menos (10^{15}), no hubo mejoras en 7 casos de práctica y 30 puntuables. Los 80 casos restantes tampoco mejoraron. Cada brazo consumió como máximo un segundo de CPU por puzzle. El límite de 72 parches acíclicos por puzzle acotó la búsqueda de checkpoints. El control reutilizó el optimizador de residuos escalados con hasta 12 grupos. El CPU del control sumó 0,3725 s y el de checkpoints 3,3712 s. La diferencia hasta 3,906 s incluye la validación, los hashes y la exportación. No hubo timeouts en la corrida final. El RSS es el máximo acumulado del proceso.

## Método y diagnóstico

Para cada salida requerida (t) y ancla (a), se deduce un posible checkpoint (h) para operaciones como (t=h+a), (t=h-a), (t=a-h) o (t=h/a). Los cocientes inversos sólo se admiten si son exactos. El checkpoint debe aparecer en el DAG original o construirse en una operación a partir de sus valores. Se buscan checkpoints que puedan atender al menos dos objetivos. El ranking favorece anclas que ya son semillas u objetivos y tienen mayor reutilización. La inserción se comprueba con el orden topológico y, cuando la cota lo permite, con S0/S1/S3 y replay. Las dependencias computadas desde el DAG original se usan como filtro heurístico. Reescribir simultáneamente un productor descartado podría deshacer algunas dependencias originales.

En el tanteo sin dicho filtro se encontraron 28 parches acíclicos y 174 107 intentos descartados por ciclos, durante 9,464 s de CPU. La variante final redujo a 594 los intentos cíclicos que llegaron a la verificación conjunta. Filtró antes 13 955 asociaciones por dependencia con el productor sustituido e incrementó a 150 los parches acíclicos evaluados. Ambas variantes quedaron bloqueadas por el número de productores alcanzables.

El siguiente contraste para esta línea es permitir checkpoints construibles en dos operaciones y estimar el costo alcanzable de cada pareja antes de elegir el conjunto de objetivos. Los resultados justifican estudiar estructuras diferentes antes de incrementar el presupuesto del ranking actual.

## Reproducción

Desde la raíz, elegir un directorio de salida nuevo.

```bash
C=experiments/research_coordination/runs/cycle_43zo97pl
PYTHONDONTWRITEBYTECODE=1 python -m unittest discover -s "$C/arithmetic" -v
mkdir "$C/arithmetic/reproduction"
PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1 python "$C/arithmetic/run.py" \
  "$C/manifest_eligible.json" "$C/arithmetic/reproduction" --seconds 1 --trials 72 --groups 12
```

Pasaron cuatro pruebas sintéticas. El manifiesto fija entradas, código, configuración y versión de Python. Los JSONL guardan los rechazos y tiempos por puzzle. Las carteras exportadas conservan hashes idénticos a sus baselines. Los tres IDs excluidos de S1 por procedencia quedaron fuera de los archivos de entrada.

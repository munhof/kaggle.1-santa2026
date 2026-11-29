# DAG-LNS con reinicios penalizados

M0 y M3 recibieron 1.00 s nominales de CPU C++ por instancia y brazo. M0 realizó un arranque. M3 dividió el mismo presupuesto en cuatro arranques con penalización aleatoria de productores, meseta y delta 5. La semilla base fue 42. Cada brazo usó un trabajador y retomó el baseline congelado.

| Muestra | Brazo | IDs | DAG distintos | DAG en banco | Válidos físicos en banco | Distancia media | Ahorro | Puzzles mejorados | CPU total (s) | RSS pico (KiB) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| practice | M0 | 20 | 8 | 8 | 8 | 0.1961 | 1 | 1 | 15.786 | 32772 |
| practice | M3 | 20 | 676 | 561 | 193 | 0.3551 | 1 | 1 | 24.856 | 51024 |
| scored | M0 | 97 | 0 | 0 | 0 | 0.0000 | 0 | 0 | 85.805 | 36240 |
| scored | M3 | 97 | 2678 | 2340 | 944 | 0.2160 | 0 | 0 | 116.857 | 94056 |

Ahorros validados por ID y programa combinado por muestra

- practice. 2 instrucciones ahorradas en 2 puzzles. Replay de 200 programas y 31364 instrucciones. practice_0116 (1), practice_0016 (1).
- scored. 0 instrucciones ahorradas en 0 puzzles. Replay de 97 programas y 12372 instrucciones. ninguna mejora.

El tiempo total por brazo incluye arranque, Python, búsqueda C++, compilación de DAG, escritura de archivos y replay. Excluye la compilación inicial del motor C++. RSS es el máximo observado entre el proceso Python y sus hijos. La distancia media es la distancia de Jaccard de los productores del banco respecto del incumbente. Los DAG se deduplican dentro de cada brazo y puzzle.

Los brazos difieren en número de reinicios, penalización, meseta y perturbación. El piloto mide el efecto conjunto de esos parámetros a presupuesto fijo. La exploración está acotada por CPU y por los límites internos del motor. El número de DAG puede variar con el entorno. La muestra puntuable contiene los 97 IDs elegibles del manifiesto filtrado por procedencia. La serie inicial se interrumpió durante M3 de práctica, antes de cualquier búsqueda puntuable. Se conservó el control M0 completo para la comparación final.

Desde la raíz del repositorio, repetir con el mismo archivo y un directorio nuevo.

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python experiments/research_coordination/runs/cycle_43zo97pl/multistart/frozen_multistart.py --seconds 1 --seed 42 --out /home/munhof/Escritorio/proyectos/competencias/kaggle/santa-2026/experiments/research_coordination/runs/cycle_43zo97pl/multistart/eligible/repeat
```

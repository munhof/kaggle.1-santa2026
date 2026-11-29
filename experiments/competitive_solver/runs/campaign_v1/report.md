# Competitive Solver v1 — campaña ejecutada

Resultado competitivo: 0 instrucciones físicas ahorradas. Resultado operativo: 97/97 scored elegibles evaluados, cartera final 12.372 instrucciones; práctica preservada en 31.323 instrucciones, 200/200 válidos. Ambas carteras pasaron replay oficial e independiente. No se ejecutaron los 1.000 scored ni se enviaron submissions.

## Auditoría previa

El conteo histórico de 176 corresponde a T1; T2 añade 53, total 229 en 25 puzzles. Los registros históricos no conservaron identidad individual suficiente para recuperar los DAG originales. Se reconstruyeron con parámetros históricos: coinciden los conteos en todas las filas; esta coincidencia no demuestra identidad histórica.

En los 229 reconstruidos: 229 circuitos completos, 229 con gap exactamente cero, 0 negativos. Todos quedaron en la causa `equal_structural_cost_no_physical_gain`. En el subconjunto T1 de 176 también hay empate estructural y físico: no existe sobrecosto de compilación que S4 pueda eliminar sobre esos DAG fijos. El bloqueo demostrado es ausencia de recetas útiles que permitan ahorrar, no pérdida por registros ni incompletitud. La infactibilidad M2 se limita al banco finito evaluado.

## Ejecución y presupuesto

| Estrategia ejecutada | CPU segundos | Ahorro físico |
|---|---:|---:|
| S0/S1/S3/S4 | 35,3654 | 0 |
| G7 LNS | 15,2715 | 0 |
| G11 Macro + Bidirectional + G8 M2 | 1,7116 | 0 |
| G9 regional | 0,3090 | 0 |
| Total campaña | 52,6575 | 0 |

T1 cubrió 97 puzzles con límite asignado de 2 segundos; ningún registro superó ese presupuesto CPU medido incluyendo hijos. T2 exploró cuatro puzzles; los adaptadores complementarios emplearon únicamente el remanente de sus 10 segundos adicionales. Se registraron 105 evaluaciones: 97 T1, cuatro T2 y cuatro complementos. No hubo errores de ejecución. La auditoría consumió 5,1898 segundos adicionales. Los tiempos excluyen el proceso de consolidación y validación final.

No hubo mejora física ni señal estructural verificada para seleccionar T3. No se habilitaron búsquedas de 300 segundos.

## Oportunidad concreta

La oportunidad más concreta es ampliar de forma dirigida las recetas regionales compatibles y recombinarlas mediante M2: reemplazar un cono cerrado por uno estrictamente más corto y comprobar el programa físico. La auditoría descarta que los 176 circuitos reconstruidos puedan mejorar por scheduling aislado. Esta oportunidad es una hipótesis fundada en el bloqueo observado, no una tasa de ahorro demostrada: G9 y M2 tampoco produjeron ahorro en esta campaña acotada.

## Implementación y límites

Los módulos reutilizan motores existentes: `portfolio.py`, `scheduler.py`, `candidate_bank.py`, `strategies.py` y el validador independiente. Las versiones aceptadas son inmutables y se exige mejora estricta antes de actualizar el incumbente. El banco G12 elimina recetas idénticas al incumbente y prioriza gap y novedad marginal. No se copió ningún generador global.

La política adaptativa contiene recompensa física/CPU, probabilidades G11 y una fracción explícita de exploración. La ejecución T1 utilizó scheduling uniforme; T2 ejecutó LNS y una extensión complementaria. Por tanto, esta corrida no acredita una evaluación completa de la eficacia del scheduler adaptativo ni una comparación equilibrada entre todas las estrategias. C5 no se repitió después de cerrar la auditoría. El criterio competitivo no se alcanzó; la cobertura operacional y el diagnóstico quedaron documentados.

Reproducción: `python3 -m experiments.competitive_solver.campaign`, luego `python3 -m experiments.competitive_solver.extend`. Los registros existentes evitan repetir T1/T2 ya comprometidos; `extend` consume solo presupuesto restante y debe revisarse antes de reanudar para evitar otra evaluación idéntica. Los hashes del manifiesto fijan entradas, módulos y carteras.

Verificación local: `python3 -m unittest discover -s experiments/competitive_solver/tests`; `python3 -m unittest discover -s experiments/competitive_solver/validator`; `python3 -m compileall -q experiments/competitive_solver`; `git diff --check`. El entorno de Python del sistema no dispone de pytest; los tests propios usan unittest.

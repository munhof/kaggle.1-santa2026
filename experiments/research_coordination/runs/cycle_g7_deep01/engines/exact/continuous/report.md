# Control continuo de HiGHS en scored_0989

**Una sola llamada certificó infactibilidad en 18,610 s de CPU.** Con el mismo banco y corte, el motor particionado de G7 seguía inconcluso a 60,008 s. Ambos ensayos mantuvieron el programa válido de 77 instrucciones. La prueba de HiGHS se refiere al corte de 76 productores en ese banco finito.

| Variante | CPU total (s) | Preparación (s) | Resolución (s de CPU) | Llamadas | Resultado | Ramas pendientes |
|---|---:|---:|---:|---:|---:|---|
| HiGHS continuo | 18,610 | 1,053 | 17,556 | 1 | INFEASIBLE | 0 |
| G7 particionado T2 | 60,008 | — | — | 12 | TIME_LIMIT | 13 |

El control tomó exactamente las 2183 reglas del banco original, con la misma huella que el checkpoint T2. En ausencia de restricciones de rama, el presolve de G7 dejó las 2183 reglas. El modelo resultante contenía 2322 variables y 5793 restricciones. El RSS pico fue de 225 400 KiB. La fase de resolución tardó 17,568 s de pared. El solver concluyó antes del límite de una sola llamada y no emitió un DAG testigo.

El límite de HiGHS usa tiempo de pared. El control descontó del presupuesto nominal de 60 s la CPU medida de preparación y registró por separado CPU y pared de la resolución. La diferencia de ~0,012 s entre CPU y pared observada en la fase de resolución fue pequeña en esta ejecución. El resultado compara un solo puzzle y un banco. Para comprobar si se generaliza, corresponde repetir ambos modos con idéntico banco, corte y límite en otros casos inconclusos. Para este ID, el control elimina la necesidad de asignar más CPU de certificación al mismo banco.

Cuatro pruebas comprueban el alcance congelado, el rechazo de un banco alterado, que el control invoca exactamente un modelo sin particiones y que preserva un resultado anterior. El módulo exacto original y sus checkpoints conservan sus hashes. Ejecutar desde la raíz del repositorio.

```bash
g7=experiments/research_coordination/runs/cycle_g7_deep01
control="$g7/engines/exact/continuous"
PYTHONPATH="$control:/tmp/santa-cycle-milp:." python -B -m unittest discover -s "$control" -v
PYTHONPATH=/tmp/santa-cycle-milp:. python -B "$control/run_control.py"
```

El segundo comando sólo comprueba entradas. La corrida usa el mismo comando con `--run` en un directorio de control nuevo junto a los artefactos de A4. El ejecutor se detiene si ya existe `metrics.json`.

[Métricas y hashes](metrics.json) · [Pruebas](tests_after.log)

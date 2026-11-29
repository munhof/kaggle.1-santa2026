# Ablación MILP con DAG recientes de M3 y DAG-LNS

La recombinación ampliada reduce calibration20 de **2653 a 2621** instrucciones en 14 IDs, con un total proyectado de **31334** en los 200 puzzles de práctica. Ahorra cinco instrucciones respecto de la recombinación anterior. Dos proceden de los programas individuales de DAG-LNS para practice_0076 y practice_0078. Las otras tres corresponden a mezclas que superan tanto la recombinación anterior como el mejor programa individual reciente.

| Cohorte | IDs | DAG recientes M3 | DAG recientes DAG-LNS | Reglas nuevas | CPU s | RSS pico KiB | Ahorro contra base | Ahorro contra el mejor control por ID |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| calibration20 | 20 | 676 | 14 | 787 | 7,350 | 200172 | 32 | 3 |
| S1 elegible | 97 | 2678 | 0 | 7464 | 5,519 | 201024 | 0 | 0 |

El mejor control por ID compara la cartera de recombinación anterior con los programas exportados por M3 y DAG-LNS y con la compilación de DAG individuales recientes seleccionados. Los programas frescos ya exportados y la recompilación individual lograron el mismo ahorro de siete instrucciones agregado en práctica. En la muestra de puntuables ambos controles conservaron las 12372 instrucciones.

| ID | Recombinación anterior | Mejor individual reciente | Mezcla recompilada | Planificador |
|---|---:|---:|---:|---|
| practice_0005 | 195 | 196 | 194 | S3 |
| practice_0016 | 186 | 194 | 185 | S1 |
| practice_0158 | 197 | 197 | 196 | S3 |

Se conserva el conjunto histórico de reglas elegido por puzzle y se agrega la unión de los DAG recientes válidos para ese mismo puzzle. El manifiesto comprueba el cohort de M3, los hashes de las entradas y las fuentes históricas y recientes. El nuevo banco reutiliza los 2678 DAG distintos archivados por M3, incluidos los que quedaron fuera de su banco final de 2340. En puntuables el log de DAG-LNS no exportó DAG para incorporar. Se deduplican reglas con la misma operación y operandos. El MILP minimiza la cantidad de productores con cierre de operandos y orden topológico, usando un hilo y un presupuesto nominal de dos segundos por puzzle. Se prueba el corte estrictamente menor que el mejor testigo estructural conocido. Un corte infactible certifica el mínimo del testigo sobre ese banco.

Se obtuvieron cinco soluciones óptimas bajo el corte en práctica y quince cortes infactibles. Los 97 cortes de puntuables fueron infactibles. El certificado se limita a los productores disponibles y al objetivo estructural con un productor por valor. El replay y la comparación de longitudes físicas deciden la incorporación de candidatos. La CPU indicada mide cargar fuentes, validar y recombinar. Los costos de generar M3 y DAG-LNS ya se registraron en sus líneas respectivas. Los valores RSS son picos acumulados del mismo proceso.

Los datos justifican recombinar la unión de bancos recientes e históricos en práctica. En puntuables, sumar 7464 productores de este generador mantuvo la frontera estructural del banco. Para el siguiente ciclo conviene medir productores aritméticamente nuevos y ricos en dependencias compartidas con los objetivos difíciles.

## Reproducción

Ejecutar desde la raíz con SciPy 1.18.1 y NumPy 2.5.5, instalados en el entorno aislado de esta corrida.

```bash
research_dir=experiments/research_coordination/runs/cycle_43zo97pl/recombination/joint
PYTHONPATH=/tmp/santa-cycle43-milp:. OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 \
  python -B -m unittest discover -s "$research_dir" -p "test_*.py"
PYTHONPATH=/tmp/santa-cycle43-milp:. OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 \
  python -B "$research_dir/joint.py" --out "$research_dir/replica"
```

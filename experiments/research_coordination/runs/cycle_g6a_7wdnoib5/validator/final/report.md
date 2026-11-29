# Validación independiente de G6-A

| Cohorte | Brazo | IDs válidos | Instrucciones | Ahorro | Puzzles mejorados |
|---|---|---:|---:|---:|---:|
| practice | C0 | 200 | 31325 | 1 | 1 |
| practice | C1 | 200 | 31325 | 1 | 1 |
| practice | C2 | 200 | 31325 | 1 | 1 |
| practice | C3 | 200 | 31325 | 1 | 1 |
| practice | Z | 200 | 31325 | 1 | 1 |
| practice | best | 200 | 31325 | 1 | 1 |
| scored | C0 | 97 | 12372 | 0 | 0 |
| scored | C1 | 97 | 12372 | 0 | 0 |
| scored | C2 | 97 | 12372 | 0 | 0 |
| scored | C3 | 97 | 12372 | 0 | 0 |
| scored | Z | 97 | 12372 | 0 | 0 |
| scored | best | 97 | 12372 | 0 | 0 |

Cada región se contrasta con la partición de productores del incumbente. La síntesis debe cerrar el contrato con semillas y las fronteras autorizadas. El DAG completo se comprueba desde semillas originales, conservando los productores sobrevivientes.

Los archivos propios de multiarranque antiguos contienen filas de una muestra anterior de 100. La carga de bancos de MILP limita los productores a los mismos 97 IDs elegibles. El generador histórico recibe por trabajador únicamente el puzzle y el programa base del mismo ID. Los hashes del manifiesto de MILP comprueban las entradas y las trazas de cada brazo.

Los brazos reemplazan únicamente programas más cortos cuyo hash y productores ejecutados coinciden con su DAG válido. Se revalidan las carteras completas exportadas. El registro conserva rechazos y empates por ID. Cada banco certificado incluye los testigos cuya aritmética y cierre se comprobaron.

La auditoría comprueba la correspondencia entre los códigos de terminación de HiGHS y los estados publicados por puzzle. Los cortes certificados se limitan al conjunto de productores de cada brazo.

La auditoría consumió 1.731 s de CPU y llegó a 69748 KiB de RSS.

Desde la raíz del repositorio, con un directorio de salida nuevo

```bash
PYTHONPATH=. python -B -m unittest discover -s experiments/research_coordination/runs/cycle_g6a_7wdnoib5/validator -v
PYTHONPATH=. python -B experiments/research_coordination/runs/cycle_g6a_7wdnoib5/validator/validate_g6.py --output replica
```

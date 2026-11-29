# Implementación y verificación del piloto

| Fase | Punto de entrada y comportamiento verificable |
|---|---|
| 0–1 | En el módulo experimental, `observe_exact` reproduce el cruce y observa el ranking de raíces. `templates` extrae cortes conectados, y `Template.evaluate` con el enlace original reconstruye la receta. |
| 2–3 | `adapters` genera enlaces de coste 0–2. El evaluador de parches cierra todas las metas sobre una copia del grafo, asigna registros, intenta el compilador con reordenamiento si hace falta y exige replay válido con ahorro estricto. |
| 4 | El runner carga sólo práctica, congela la muestra y prepara el banco. `run_arm` parte del mismo programa para cada brazo, contabiliza CPU, emite eventos y devuelve la mejor sustitución individual. |
| 5 | Exporta E0, E1, E2 y el mínimo combinado por ID. Completa los otros 180 programas desde el baseline. `scripts.validate_submission.verify` vuelve a leer las cuatro carteras y verifica los 200 IDs, tamaño de la celda y todas las instrucciones. |
| 6 | `summarize` calcula rendimientos, diferencias con signo, contribución exclusiva y criterio para ampliar. Un error de brazo deja el baseline para ese ID y bloquea el avance. |

Pruebas desde la raíz:

```bash
python -m unittest tests.test_experimental_recipe_transfer tests.test_recipe_transfer_pilot
python -m unittest discover -s tests
```

El sintético compartido permite recuperar con E2 el parche 7=5+2, 21=7·3, 23=21+2. Las pruebas de fases 0–3 cubren repetición de hoja, capas de adaptadores, divisiones, rango, dependencia externa, ciclo, fallo de asignación y empate físico. Las de runner comprueban además la estratificación, la independencia de los brazos y el cómputo de contribución exclusiva.

La interfaz de este runner ejecuta únicamente el piloto. La decisión sobre los 200 IDs de búsqueda es posterior al análisis; la validación de una cartera de 200 filas es parte del piloto. [Módulo de fases 0–3](../../scripts/experimental_recipe_transfer.py) · [Runner](../../scripts/recipe_transfer_pilot.py)

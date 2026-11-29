# A1 · Banco de mejoras conocidas

El banco congeló 24 casos distribuidos en tres conjuntos de ocho. Cada conjunto contiene dos casos sintéticos con óptimo demostrado, cuatro degradaciones de práctica y dos pares históricos propios. El holdout incluye los cuatro tamaños de región de la clase B, con seis, ocho, diez y doce productores.

| Clase | Casos | Ahorro testigo por caso | Alcance del testigo |
|---|---:|---:|---|
| A | 6 | 2–6 | Mínimo aritmético certificado y físicamente ejecutable |
| B | 12 | 4–11 | Programa de práctica anterior a una degradación construida |
| C | 6 | 1–11 | Mejora histórica propia con reducción lógica y física |

La generación consumió 0,068 s de CPU. El reparto se calcula mediante SHA-256 con semilla 42. Cada caso B y C procede de un puzzle de práctica distinto. La clase B se reparte por banda de tamaño, con un caso de cada banda por conjunto.

## Construcción

- **A.** Un circuito aditivo conectado parte de una sola semilla y construye una o dos metas. La búsqueda BFS enumera capas sobre conjuntos de valores disponibles, con las cuatro operaciones exactas, enteros positivos y el límite del puzzle. La cantidad de metas faltantes es una cota inferior. El modelo permite retener todos los resultados, por lo que su mínimo acota el costo físico. El testigo de igual longitud se asigna a registros y pasa replay.
- **B.** Se toma un DAG vivo del programa propio de práctica. Se reemplaza un producto por una cadena aditiva que produce el mismo valor. Cuatro casos reemplazan simultáneamente dos productos con un prefijo aditivo compartido. Los consumidores externos conservan sus valores de entrada. La nueva clausura se compila en 48 registros. Una auditoría de definiciones físicas exige que cada instrucción contribuya a una meta, incluso cuando se reutiliza una ranura. Se conserva el caso cuando su programa es estrictamente más largo que el testigo original.
- **C.** Se toman pares de la cartera propia de DAG-LNS y la nueva cartera propia de G8. Se exige que el programa nuevo tenga menor longitud física y menor cierre de productores que el anterior. Los hashes y el ID de procedencia constan en el testigo.

El archivo público contiene los programas de entrada, las etiquetas y las características medibles. Para A y B, la pista de región enumera únicamente valores producidos por las instrucciones disponibles en la entrada. Mide recuperación dado ese corte. La clase C omite pistas y requiere seleccionar regiones. La cantidad de registros destino distintos es una aproximación de presión que facilita comparar casos. El archivo de evaluación conserva los programas cortos, sus costos y los certificados.

## Reproducción

Ejecutar desde la raíz en un directorio de salida nuevo.

```bash
D=experiments/research_coordination/runs/cycle_g9_regional01/benchmark
PYTHONPATH=. python -B -m unittest discover -s "$D" -p test_generate.py
PYTHONPATH=. python -B -m unittest discover -s tests -p test_global_regions.py
PYTHONPATH=. python -B "$D/generate.py" --output "$D/reproduction"
```

Pasaron cuatro pruebas nuevas y cuatro de regresión. La réplica produjo el mismo archivo público byte por byte y reprodujo las soluciones y certificados. La única variación de los testigos fue la medición de CPU en las seis ejecuciones de BFS. Los hashes de la generación canónica los fija el manifiesto. El sintetizador recibe el archivo público. El evaluador usa el archivo de testigos después de la búsqueda. [Manifiesto](manifest.json) · [Comprobación](verification.json)

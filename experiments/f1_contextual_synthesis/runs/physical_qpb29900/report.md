# F1 físico sobre las regiones certificadas de R2

En los 20 receptores, 0 de 2163 contratos extendidos distintos admitieron una construcción más corta. El mejor resultado por ID sumó 31656 instrucciones en 200 programas verificados por replay. El ahorro fue 0 (0.000 %).

## Fronteras y control histórico

Se recuperaron 317/317 regiones por hash de puzzle y posiciones. Se contrastaron los contratos con el programa congelado y los certificados BFS con las líneas originales del archivo de eventos. El manifiesto fija los hashes de los datos, de la cartera y de los módulos utilizados. Las regiones conservan los índices de instrucciones, entradas, salidas, usos externos y objetivos transitorios.

En 301 regiones había un valor extra en el registro de entrada de la primera operación seleccionada. Se demostró una frontera física en 311, de las cuales 295 tenían al menos un externo elegible y 16 carecían de él. Se contaron 6721 parejas región–valor elegibles, deduplicando registros con el mismo contenido. Ambos brazos cubrieron en conjunto 32.2 % de esas parejas.

De los 159 cortes intercalados, 153 admitieron agrupar la región en la primera posición manteniendo todas las operaciones externas en su orden, con replay completo y sin instrucciones adicionales. La asignación sólo sobrescribe copias redundantes o valores sin usos posteriores. El resto quedó pendiente de otra frontera o de F1 lógico. Las posiciones de registros y los objetivos ya cubiertos en la frontera se guardaron en external_values.jsonl.

## Comparación con presupuesto idéntico

| Brazo | Contratos | Óptimos sin reducción | Mejoras locales | Inconclusos | Estados expandidos | CPU BFS (s) | CPU ordenación (s) | Total físico |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| F0 histórico | 317 | 317 | 0 | 0 | — | — | — | 31656 |
| F1-Random | 1344 | 1344 | 0 | 0 | 6057 | 0.13609 | 0.00402 | 31656 |
| F1-Guided | 1344 | 1344 | 0 | 0 | 6035 | 0.13250 | 0.04337 | 31656 |

Hubo 525 contratos compartidos entre brazos. La cota de una instrucción por salida faltante ya igualaba el costo original en 1010/2163 contratos distintos. Para los demás, BFS exploró por capas con aritmética positiva, divisiones exactas, value_limit del receptor y profundidad estrictamente inferior al testigo original. OPTIMAL certifica el mínimo para ese conjunto de entradas. TIMEOUT deja la pregunta abierta. Contratos inválidos: 0.

## Tamaño de las regiones

| Operaciones | Regiones F0 | Ensayos R / G | Mejoras R / G |
|---|---:|---:|---:|
| 3 | 272 | 1169 / 1169 | 0 / 0 |
| 4–5 | 45 | 175 / 175 | 0 / 0 |
| 6–8 | 0 | 0 / 0 | 0 / 0 |

## Conversión física y costo

Hubo 0 regiones con una construcción local más corta. Se enviaron 0 contratos distintos a la etapa de inserción. Se obtuvieron 0 compilaciones válidas S0/S1/S3 y 0 puzzles con ahorro físico. La proporción de conversión y la CPU por instrucción ahorrada quedan indefinidas por denominador cero.

Cada reemplazo debe conservar las salidas consumidas fuera del corte y los objetivos transitorios. El testigo físico conserva el prefijo y usa registros ya presentes. El selector compara la cartera de origen con las tres planificaciones sobre productores alcanzables. También se retiene el testigo directo si mejora estrictamente el original y empata o supera al selector. La diferencia entre longitudes directa y replanificada permite auditar la procedencia de la mejora.

CPU del proceso hasta la exportación y el replay de las tres carteras: 0.8620 s. CPU de inserción, planificación y validación de candidatos: 0.0000 s. La escritura del informe queda fuera de ese tiempo. Los presupuestos de búsqueda son máximos, medidos con process_time y comprobados entre expansiones. La compilación posterior a ambos brazos se deduplica por región y valor.

Ningún valor adicional obtuvo ahorro. Ambas políticas empataron en calidad física y local. Los rechazos se produjeron en la búsqueda local y en la prueba de frontera. Las seis variantes de compilación de experimentos previos quedan fuera de este ensayo.

## Receptores

| Puzzle | Original | Aleatoria | Dirigida | Combinada |
|---|---:|---:|---:|---:|
| practice_0005 | 199 | 199 | 199 | 199 |
| practice_0116 | 60 | 60 | 60 | 60 |
| practice_0076 | 291 | 291 | 291 | 291 |
| practice_0057 | 226 | 226 | 226 | 226 |
| practice_0118 | 35 | 35 | 35 | 35 |
| practice_0044 | 195 | 195 | 195 | 195 |
| practice_0035 | 235 | 235 | 235 | 235 |
| practice_0078 | 241 | 241 | 241 | 241 |
| practice_0099 | 123 | 123 | 123 | 123 |
| practice_0109 | 130 | 130 | 130 | 130 |
| practice_0030 | 131 | 131 | 131 | 131 |
| practice_0066 | 101 | 101 | 101 | 101 |
| practice_0042 | 154 | 154 | 154 | 154 |
| practice_0016 | 204 | 204 | 204 | 204 |
| practice_0143 | 138 | 138 | 138 | 138 |
| practice_0158 | 203 | 203 | 203 | 203 |
| practice_0039 | 6 | 6 | 6 | 6 |
| practice_0125 | 3 | 3 | 3 | 3 |
| practice_0051 | 5 | 5 | 5 | 5 |
| practice_0072 | 5 | 5 | 5 | 5 |

## Fronteras pendientes

- practice_0005 [25, 192, 193]. 48 registros ocupados por valores aún necesarios.
- practice_0005 [24, 25, 192, 193]. 48 registros ocupados por valores aún necesarios.
- practice_0016 [62, 80, 86]. 48 registros ocupados por valores aún necesarios.
- practice_0016 [59, 88, 95, 96]. 48 registros ocupados por valores aún necesarios.
- practice_0016 [3, 4, 172, 173]. 48 registros ocupados por valores aún necesarios.
- practice_0016 [32, 127, 179]. 48 registros ocupados por valores aún necesarios.

## Interpretación y reproducción

**C — Ampliar regiones.** El piloto se concentra en regiones de tres operaciones y carece de observaciones de seis a ocho. Para el siguiente ensayo, seleccionar regiones de seis a ocho con frontera física probada y con más productores que salidas faltantes. Certificar primero F0, luego comparar los mismos dos brazos F1. El piloto deja abiertas tanto las parejas no seleccionadas como la utilidad de dos entradas o de reemplazos simultáneos.

Desde la raíz del repositorio, ejecutar

```bash
python -m scripts.f1_contextual_pilot --seed 26 --values 5 --seconds 0.055 --cap 500
python -m unittest discover -s tests
```

Cada ejecución crea un directorio nuevo. Se ordenan los valores físicos por entero antes de la permutación determinista por región. La ordenación dirigida prioriza coincidencia con una salida, salidas alcanzables en un paso usando el externo, coincidencia con un productor interno, distancia y máximo común divisor. La ordenación afecta únicamente a la selección de entradas. El mismo BFS de R2 determina la optimalidad.

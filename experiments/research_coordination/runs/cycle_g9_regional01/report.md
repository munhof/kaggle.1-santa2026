# G9 · Superoptimización aritmética regional

El experimento de recuperación superó la puerta de promoción. G9 mejoró **6 de 8 casos del holdout** con un ahorro físico de **29 instrucciones**. El control G8 sobre los mismos cortes obtuvo el mismo resultado. El contraste favorece buscar sobre contratos regionales. La nueva poda de G9 todavía carece de una ventaja de recuperación medida frente a G8 regional.

La puerta habilitó 12 puzzles puntuables congelados. El primer pase encontró **cero sustituciones más cortas** en sus 96 contratos. La investigación sólo accedió a los puzzles elegibles y los programas propios autorizados. El control histórico de 128 182 se verificó contra el hash congelado y la suma de la atribución. [Manifiesto](manifest.json) · [Muestras](cohorts.json) · [Promoción](promotion.json)

## P0 · Qué busca G9

G9 reutiliza el código C++20 de G8. Si una salida requerida ya se puede construir legalmente, la produce antes de ramificar sobre nuevos auxiliares. En el modelo monotónico, esa salida necesita al menos un productor y sus consumidores pueden leerla después. Adelantarla permite eliminar la futura emisión de ese mismo valor sin aumentar el costo. La regla opera sobre los valores de entrada declarados del contrato.

A3 vuelve a calcular las obligaciones de salida con las metas y los consumidores externos, conserva los productores supervivientes, y comprueba el cierre completo desde las semillas iniciales. Para desempatar físicamente se usan S0/S1/S3 y S4 condicionado al presupuesto. Las cotas exactas quedan ligadas al contrato y a la profundidad. Un checkpoint conserva las profundidades descartadas y la ejecución nativa reconstruye el trabajo de la profundidad pendiente.

En el control P0 con dependencia externa, ambos motores convirtieron un corte de cinco productores en cuatro. El programa completo pasó de seis a cinco pasos. M2 certificó cinco productores en un banco de diez reglas. En otro control de varias salidas, G9 usó una visita principal y siete salidas forzadas frente a 449 visitas de G8. En el control sin salidas tempranas, ambos agotaron 0,08 s y conservaron la misma cota. [Motor y pruebas](regional_synthesis/report.md) · [Integración y M2](integration/report.md)

## P1 · Recuperación de mejoras conocidas

Se congelaron 24 casos, ocho por conjunto. Cada conjunto tiene dos sintéticos con óptimo comprobado, cuatro degradaciones con operaciones vivas y dos mejores programas históricos propios. El evaluador valida los testigos por separado. La separación se aplicó por protocolo y archivos en un espacio compartido. Los motores leyeron las entradas públicas y la configuración quedó fijada antes de ejecutar el holdout. [Generación](benchmark/report.md) · [Configuración congelada](holdout_freeze.json)

| Motor | A | B | C | Recall físico | Instrucciones | CPU (s) |
|---|---:|---:|---:|---:|---:|---:|
| DAG-LNS histórico | 2/2 | 2/4 | 0/2 | 4/8 | 20 | 4,313 |
| G5-A independiente | 2/2 | 0/4 | 0/2 | 2/8 | 8 | 6,033 |
| G8, puzzle completo | 2/2 | 0/4 | 0/2 | 2/8 | 8 | 6,054 |
| G8, regional | 2/2 | 4/4 | 0/2 | 6/8 | 29 | 0,590 |
| G9, regional | 2/2 | 4/4 | 0/2 | 6/8 | 29 | 0,642 |

A y B exponen la ubicación del corte para los dos brazos regionales. El programa más corto y sus productores quedan bajo el control del evaluador. Con el selector sin pistas, ambos recuperaron 6/8 y ahorraron 25 instrucciones. Con pistas, G9 produjo 24 SAT regionales y 23 reducciones globales y físicas. Una salida local quedó sin injerto viable. En B, el caso con la degradación doble de 12 productores requirió más recuperación y se obtuvo un ahorro de siete con el corte provisto y cuatro sin pista. C fue la clase más difícil. Sus dos mejoras propias quedaron fuera de lo que recuperó cualquier brazo en el holdout.

Los brazos compartieron el tope nominal de un segundo por caso. El control DAG-LNS excedió ese tope en tres casos por 11–60 ms incluidos los costos de envoltura. G8 y G9 regionales usaron el mismo reloj de CPU nativo. El control G8 completo conservó su reloj nativo original. La CPU total de cada caso es una cota superior del tiempo hasta la primera mejora. El piloto no instrumentó el instante interno de la primera mejora de todos los controles. No hubo falsos positivos de replay. [Auditoría del holdout](validator/holdout_audited.json) · [Detalle por tamaños y límites](validator/holdout_verification.json)

## P2 y P3 · Regiones reales

| Muestra | Tamaños | Contratos | SAT | UNSAT | TIME_LIMIT | Globales menores | Físicamente menores por intento | CPU (s) |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Práctica | 5–8 | 36 | 4 | 26 | 6 | 4 | 4 | 7,697 |
| Práctica | 9–12 | 36 | 5 | 26 | 5 | 5 | 4 | 5,776 |
| S1 | 5–8 | 48 | 0 | 36 | 12 | 0 | 0 | 17,057 |
| S1 | 9–12 | 48 | 0 | 29 | 19 | 0 | 0 | 20,227 |

En práctica, dos programas retuvieron una mejora estricta. En `practice_0143`, un corte de cinco productores y cuatro salidas pasó a cuatro productores. Su tamaño y longitud global bajaron de 136 a 135, con S0. El DAG original siguió en 136 pasos al recompilarlo. En `practice_0087`, un corte de diez productores con ocho salidas pasó a nueve, y el programa bajó de 220 a 219 con S3. Un segundo corte de 12 produjo también un DAG de 219 nodos y el compilador conservó los 220 pasos. M2 encontró DAG óptimos en los bancos finitos de estos dos puzzles e igualó los programas directos. En S1 no hubo pares de DAG candidatos aptos para M2.

Los contratos pequeños cerraron con más frecuencia. El paso a 9–12 en S1 elevó de 12 a 19 los límites alcanzados sobre 48 cortes por grupo. Las 65 pruebas locales de infactibilidad fijan sus entradas y salidas y el límite aritmético real. Quedaron 31 contratos inconclusos tras R1. Una región demostrada mínima bajo sus entradas podría cambiar si se amplía el contrato.

## Seguimiento y decisión

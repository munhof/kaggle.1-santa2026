# Contrato común y protocolo G6-A

La unidad que se reemplaza es un conjunto de productores del DAG de un puzzle. Para un bloque de metas, el DAG superviviente conserva el cierre de dependencias de las metas restantes y de cualquier valor retenido como frontera. Las salidas que hay que sintetizar son las metas del bloque que todavía quedan sin productor. El complemento del DAG superviviente se registra con sus aristas de entrada y salida para poder auditar el corte.

Las semillas originales tienen costo cero. En un circuito regional anclado, un valor frontera puede usarse como entrada sólo si tiene una prueba de construcción en el superviviente. Al unir el circuito con ese DAG, se conserva un único productor por valor y se comprueba el cierre completo desde las semillas. En el MILP los productores de la frontera cuentan en el objetivo si el DAG final los utiliza. Tampoco existe obligación de seleccionar la receta original de una frontera cuando el banco contiene otra válida.

La ablación Z pide las mismas salidas y usa los mismos bloques, constructores y límites de generación. Los constructores de Z reciben únicamente las semillas originales. Si producen por sí mismos un valor que coincide con uno ya calculado, la coincidencia puede aprovecharse al unir los DAG. En ese caso, el generador no recibió ese valor como entrada.

| Brazo | Banco para el MILP |
|---|---|
| C0 | Incumbente, histórico propio y bancos independientes G5-A/G5-B |
| C1 | C0 y circuitos regionales G6-A del constructor de bases |
| C2 | C0 y circuitos regionales G6-A del constructor de hubs |
| C3 | C0 y ambos bancos anclados |
| Z | C0 y ambos bancos regionales con semillas originales |

C0 reproduce la composición del banco anterior con el incumbente actual. C1 y C2 aíslan el aporte de cada generador bajo el mismo evaluador. C3 mide qué descubre la unión. Z permite atribuir diferencias a las entradas explícitas. La distancia de Jaccard se registra como telemetría. Los presupuestos de síntesis y MILP se guardan por separado.

Una mejora estructural requiere un cierre global válido con menos productores que el DAG original. Una mejora competitiva requiere un programa físico válido estrictamente más corto. La compilación parte de S0/S1/S3 y considera S4 en los casos definidos por el evaluador. En cada brazo se conserva el programa de referencia cuando ninguna alternativa lo acorta. Los estados del solver sólo describen el corte y banco finito de esa llamada.

El piloto parte de los 20 IDs congelados de calibration20 y de una cartera de práctica de 200/200 programas con 31326 instrucciones. Su puntuación en la muestra es 2613. La segunda etapa usa exclusivamente los 97 IDs elegibles de S1, con 12372 instrucciones. Los CSV, cohortes y atribución se congelan por SHA-256. El coordinador da paso a una corrida intensiva por vez.

# Auditoría G12

Los 176 candidatos históricos no fueron persistidos: E3 guardó conteos por puzzle y hash del ganador incumbente, no los DAG ni hashes de cada candidato. historical_slots.jsonl explicita esta pérdida de trazabilidad. La reconstrucción se distingue del histórico y no establece identidad individual.

{
  "historical_count": 229,
  "historical_puzzles": 25,
  "reconstructed_count": 229,
  "causes": {
    "equal_structural_cost_no_physical_gain": 229
  },
  "gaps": {
    "0": 229
  },
  "complete": 229,
  "cpu_seconds_including_children": 5.189801,
  "historical_identity_recoverable": false,
  "m2_scope": "finite recipe bank only",
  "physical_s4": "not required if no spill and structural cost equals physical incumbent"
}

El código G12 injerta las soluciones parciales sobre el grafo superviviente y verifica todas las metas antes de empaquetar: los candidatos entregados son circuitos completos; el contexto no se contabiliza como gratuito. INFEASIBLE M2 exige mejorar estrictamente el costo estructural del incumbente en un banco finito y no certifica optimalidad global.

Desglose: los 176 corresponden exclusivamente T1 (100 piloto + 76 expansión); T2 suma 53 adicionales. Se reprodujeron exactamente todos los conteos por fila. Los 229 reconstruidos tienen gap exactamente cero, todas las metas cubiertas y costo físico exactamente igual al incumbente sin overhead. Ninguno tiene gap negativo. La oportunidad de scheduling sobre estos DAG no puede superar su propio costo lógico sin cambiar recetas.

S4 no se ejecutó en esta auditoría: los compiladores S0/S1/S3 ya alcanzan el número de productores únicos del DAG, una cota inferior para ejecutar esas recetas fijas. Se necesitan recetas estructuralmente más baratas, no sólo otro orden. Spill y recomputaciones individuales no fueron instrumentados; overhead total medido = 0.

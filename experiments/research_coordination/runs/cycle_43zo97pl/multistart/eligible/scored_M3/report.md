# Reporte Multi-Start DAG-LNS (scored_M3 · M3)

- **Dataset:** `scored_eligible_puzzles.csv` (97 puzzles) | **Arm:** `M3` (`mode=random`, `lambda=1.0`, `delta=5`, `plateau=True`, `restarts=4`)
- **Cartera:** 12372 → **12372** (**ahorro físico: 0** en **0/97** puzzles)
- **Diversidad (banco):** `95/97` puzzles con alternativas (`95` físicamente válidas) | `2340` DAGs en banco (`944` físicos válidos) | `2678` únicos
- **Distancias al incumbente:** media=`0.216`, mediana=`0.1856`, máx=`0.8571`
- **Productores / hubs nuevos en banco:** `7701` productores exclusivos, `1236` hubs nuevos
- **Movimientos exploratorios:** estados=`3304`, mesetas=`1707`, uphill=`1209`, tabu=`10703`
- **Cómputo:** asignada=`97.0s` | C++=`96.05s` | compilación=`13.61s` | pared=`116.58s` | RSS hijos=`93800` KiB
- **Validación independiente:** `OK` (97 programas válidos, 12372 instrucciones)


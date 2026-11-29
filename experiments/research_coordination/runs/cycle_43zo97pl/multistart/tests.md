# Pruebas de reinicio penalizado

La prueba del adaptador falló por módulo ausente antes de la implementación. La prueba del manifiesto de brazo falló por función ausente antes de agregar la comprobación. Después del cambio pasaron las cuatro pruebas dirigidas. Cubren orden y unicidad de IDs, igualdad del presupuesto nominal, integridad de la configuración de un brazo reutilizado y selección estricta del mejor programa dentro de la muestra.

```bash
PYTHONDONTWRITEBYTECODE=1 python -m unittest discover \
  -s experiments/research_coordination/runs/cycle_43zo97pl/multistart \
  -p 'test_frozen_multistart.py'
```

Pasaron también tres pruebas sintéticas existentes con el binario del directorio exclusivo. Cubren normalización de recetas y distancia de Jaccard, diversidad del banco y reproducibilidad de las semillas con penalización, meseta y perturbación.

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:tests python - <<'PY'
from pathlib import Path
import unittest
from elf_calculator.optimizers import dag_lns_driver

dag_lns_driver.BIN_DIR = Path(
    'experiments/research_coordination/runs/cycle_43zo97pl/multistart/.bin'
).resolve()
suite = unittest.defaultTestLoader.loadTestsFromNames([
    'test_dag_lns_multistart.TestPhase21Multistart.test_canonicalization_and_distance',
    'test_dag_lns_multistart.TestPhase21Multistart.test_diversity_bank_selection',
    'test_dag_lns_multistart.TestPhase21Multistart.test_penalization_plateau_perturbation_and_reproducibility',
])
assert unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful()
PY
```

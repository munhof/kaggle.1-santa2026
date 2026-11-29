"""Comparación M0/M3 sobre las muestras del manifiesto de coordinación."""
import argparse
import csv
import json
import os
from pathlib import Path
import resource
import subprocess
import sys
from time import perf_counter

from elf_calculator.optimizers import dag_lns_driver as driver
from scripts import run_dag_lns_multistart as multistart
from scripts.run_dag_lns import load_portfolio
from scripts.validate_submission import verify

FOLDER = Path(__file__).resolve().parent
MANIFEST = FOLDER.parent / "manifest_eligible.json"
ARMS = ("M0", "M3")


def read(path):
    return json.loads(Path(path).read_text())


def write(path, data):
    with path.open("x") as out:
        json.dump(data, out, indent=2)
        out.write("\n")


def checked_ids(dataset):
    ids = read(dataset["ids_file"])["selected_ids"]
    if ids != dataset["ids"] or len(ids) != len(set(ids)):
        raise ValueError("La selección difiere del manifiesto congelado")
    return ids


def collect_improvements(base, ids, portfolios):
    selected = set(ids)
    candidates = {}
    for portfolio in portfolios:
        if portfolio.keys() != base.keys():
            raise ValueError("IDs de cartera incompletos")
        for pid, program in portfolio.items():
            original = base[pid]
            if pid not in selected and program != original:
                raise ValueError(f"Cambio fuera de muestra en {pid}")
            if len(program) > len(original):
                raise ValueError(f"Regresión en {pid}")
            if len(program) < len(candidates.get(pid, original)):
                candidates[pid] = program
    return candidates


def parse_for_arm(dataset, arm, seconds, seed, folder):
    options = [
        "--puzzles", dataset["puzzles"], "--baseline", dataset["baseline"],
        "--subset-file", dataset["ids_file"], "--arm", arm,
        "--seconds", str(seconds), "--seed", str(seed), "--workers", "1",
        "--out-dir", str(folder), "--run-id", folder.name,
    ]
    if Path(dataset["puzzles"]).name == "puzzles.csv" or any(
            pid.startswith("scored_") for pid in dataset.get("ids", ())):
        options.append("--allow-scored-experiment")
    return multistart.parse_args(options)


def measure_arm(dataset, arm, seconds, seed, folder, cache):
    driver.BIN_DIR = cache
    wall_start = perf_counter()
    args = parse_for_arm(dataset, arm, seconds, seed, folder)
    multistart.run_multistart_experiment(args)
    usage = resource.getrusage(resource.RUSAGE_SELF)
    children = resource.getrusage(resource.RUSAGE_CHILDREN)
    write(folder / "resources.json", {
        "cpu_seconds": usage.ru_utime + usage.ru_stime + children.ru_utime + children.ru_stime,
        "cpu_python_seconds": usage.ru_utime + usage.ru_stime,
        "cpu_children_seconds": children.ru_utime + children.ru_stime,
        "max_rss_kib": max(usage.ru_maxrss, children.ru_maxrss),
        "max_rss_python_kib": usage.ru_maxrss,
        "max_rss_child_kib": children.ru_maxrss,
        "wall_seconds": perf_counter() - wall_start,
    })


def verify_dataset(dataset):
    for path, digest in dataset["sha256"].items():
        if driver.sha256_file(Path(path)) != digest:
            raise ValueError(f"Hash distinto de la entrada congelada: {path}")
    return checked_ids(dataset)


def checked_arm(dataset, manifest, arm, seconds, seed):
    return (
        manifest["target_ids"] == dataset["ids"]
        and manifest["puzzles_sha256"] == dataset["sha256"][dataset["puzzles"]]
        and manifest["baseline_sha256"] == dataset["sha256"][dataset["baseline"]]
        and manifest["arm"] == arm
        and manifest["workers"] == 1
        and manifest["worker_kwargs"]["total_seconds"] == seconds
        and manifest["worker_kwargs"]["base_seed"] == seed
    )


def dataset_run(shared, name, seconds, base_seed, out, env, reuse_practice_control):
    dataset = shared["datasets"][name]
    ids = verify_dataset(dataset)
    base = load_portfolio(Path(dataset["baseline"]))
    reports, portfolios = {}, []
    for arm in ARMS:
        folder = out / f"{name}_{arm}"
        if name == "practice" and arm == "M0" and reuse_practice_control:
            folder = FOLDER / "practice_M0"
        else:
            cmd = [sys.executable, str(Path(__file__).resolve()), "--execute-arm", name, arm,
                   "--seconds", str(seconds), "--seed", str(base_seed), "--out", str(out)]
            with (out / f"{folder.name}.log").open("x") as log:
                subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, env=env, check=True)
        result = read(folder / "summary.json")
        arm_manifest = read(folder / "manifest.json")
        if not checked_arm(dataset, arm_manifest, arm, seconds, base_seed) or not result["validation_ok"]:
            raise ValueError(f"Corrida fuera de contrato: {name}/{arm}")
        portfolio_file = folder / "portfolio_experimental.csv"
        if driver.sha256_file(portfolio_file) != result["portfolio_sha256"]:
            raise ValueError(f"Cartera del brazo modificada: {folder}")
        reports[arm] = dict(result, **read(folder / "resources.json"), source=str(folder))
        portfolios.append(load_portfolio(portfolio_file))

    improvements = collect_improvements(base, ids, portfolios)
    expected_total = sum(len(improvements.get(pid, program)) for pid, program in base.items())
    portfolio_path = out / f"{name}.csv"
    with portfolio_path.open("x", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(["id", "program"])
        writer.writerows((pid, json.dumps(improvements.get(pid, code), separators=(",", ":")))
                         for pid, code in base.items())
    replay = verify(Path(dataset["puzzles"]), portfolio_path)
    if replay != (dataset["full_ids"], expected_total):
        raise ValueError(f"Replay del resultado combinado {name}: {replay}")
    verify_dataset(dataset)
    return {
        "cpu_seconds": sum(r["cpu_seconds"] for r in reports.values()),
        "max_rss_kib": max(r["max_rss_kib"] for r in reports.values()),
        "evaluated": len(ids),
        "candidates": sum(r["unique_diverse_dags"] for r in reports.values()),
        "saved": dataset["full_baseline"] - expected_total,
        "improved": len(improvements),
        "improved_ids": {pid: len(base[pid]) - len(code) for pid, code in improvements.items()},
        "replay": replay,
        "portfolio_sha256": driver.sha256_file(portfolio_path),
        "arms": reports,
    }


def report(results, seconds, seed, out):
    lines = [
        "# DAG-LNS con reinicios penalizados", "",
        f"M0 y M3 recibieron {seconds:.2f} s nominales de CPU C++ por instancia y brazo. "
        f"M0 realizó un arranque. M3 dividió el mismo presupuesto en cuatro arranques "
        f"con penalización aleatoria de productores, meseta y delta 5. La semilla base fue {seed}. "
        "Cada brazo usó un trabajador y retomó el baseline congelado.", "",
        "| Muestra | Brazo | IDs | DAG distintos | DAG en banco | Válidos físicos en banco | Distancia media | Ahorro | Puzzles mejorados | CPU total (s) | RSS pico (KiB) |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, result in results.items():
        for arm, r in result["arms"].items():
            lines.append(
                f"| {name} | {arm} | {r['puzzles_count']} | {r['unique_diverse_dags']} | "
                f"{r['bank_dags_total']} | {r['bank_valid_physical_total']} | "
                f"{r['mean_distance_to_incumbent']:.4f} | {r['subset_saved']} | "
                f"{r['improved_puzzles_count']} | {r['cpu_seconds']:.3f} | {r['max_rss_kib']} |"
            )
    lines.extend(["", "Ahorros validados por ID y programa combinado por muestra", ""])
    for name, result in results.items():
        details = ", ".join(f"{pid} ({saved})" for pid, saved in result["improved_ids"].items()) or "ninguna mejora"
        lines.append(
            f"- {name}. {result['saved']} instrucciones ahorradas en {result['improved']} puzzles. "
            f"Replay de {result['replay'][0]} programas y {result['replay'][1]} instrucciones. {details}."
        )
    lines.extend([
        "", "El tiempo total por brazo incluye arranque, Python, búsqueda C++, compilación de DAG, "
        "escritura de archivos y replay. Excluye la compilación inicial del motor C++. "
        "RSS es el máximo observado entre el proceso Python y sus hijos. La distancia media es "
        "la distancia de Jaccard de los productores del banco respecto del incumbente. "
        "Los DAG se deduplican dentro de cada brazo y puzzle.", "",
        "Los brazos difieren en número de reinicios, penalización, meseta y perturbación. "
        "El piloto mide el efecto conjunto de esos parámetros a presupuesto fijo. "
        "La exploración está acotada por CPU y por los límites internos del motor. "
        "El número de DAG puede variar con el entorno. La muestra puntuable contiene los 97 IDs elegibles "
        "del manifiesto filtrado por procedencia. La serie inicial se interrumpió durante M3 de práctica, "
        "antes de cualquier búsqueda puntuable. Se conservó el control M0 completo para la comparación final.", "",
        "Desde la raíz del repositorio, repetir con el mismo archivo y un directorio nuevo.", "",
        "```bash",
        f"PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python {Path(__file__).relative_to(Path.cwd())} "
        f"--seconds {seconds} --seed {seed} --out {out}/repeat",
        "```", "",
    ])
    (out / "report.md").write_text("\n".join(lines))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=FOLDER)
    parser.add_argument("--seconds", type=float, default=1)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--execute-arm", nargs=2, help=argparse.SUPPRESS)
    parser.add_argument("--reuse-practice-control", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(FOLDER) or not 0 < args.seconds <= 1:
        parser.error("Las salidas deben quedar dentro de multistart y el presupuesto por brazo es de hasta 1 s")
    shared = read(MANIFEST)
    cache = out / ".bin"
    if args.execute_arm:
        name, arm = args.execute_arm
        dataset = shared["datasets"][name]
        verify_dataset(dataset)
        measure_arm(dataset, arm, args.seconds, args.seed, out / f"{name}_{arm}", cache)
        return
    out.mkdir(parents=True, exist_ok=True)
    scratch = out / "scratch"
    scratch.mkdir(exist_ok=True)
    os.environ["TMPDIR"] = str(scratch)
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    driver.BIN_DIR = cache
    binary = driver.ensure_binary()
    write(out / "manifest.json", {
        "shared_manifest_sha256": driver.sha256_file(MANIFEST),
        "seconds_per_arm_and_puzzle": args.seconds,
        "seed": args.seed,
        "arms": {arm: multistart.ARM_PRESETS[arm] for arm in ARMS},
        "workers": 1,
        "reuse_practice_control": args.reuse_practice_control,
        "binary": binary,
        "sha256_sources": {str(path): driver.sha256_file(Path(path))
                           for path in (__file__, multistart.__file__, driver.__file__)},
    })
    results = {}
    for name in shared["datasets"]:
        results[name] = dataset_run(shared, name, args.seconds, args.seed, out, env, args.reuse_practice_control)
        r = results[name]
        print(name, {key: r[key] for key in ("saved", "improved", "cpu_seconds", "max_rss_kib")}, flush=True)
    write(out / "summary.json", results)
    report(results, args.seconds, args.seed, out)


if __name__ == "__main__":
    main()

"""Publish a staged run after sealing its artifact manifest."""
import argparse
import json
from pathlib import Path
from tempfile import mkdtemp

from run_g6_milp import HERE, ROOT, evaluate_cohort, sha256_file


def finalize_manifest(out):
    path = out / "manifest.json"
    manifest = json.loads(path.read_text())
    manifest["output_sha256"].pop("manifest.json", None)
    for source in (Path(__file__).resolve(), HERE / "test_scored_manifest.py"):
        manifest["input_sha256"][str(source.relative_to(ROOT))] = sha256_file(source)
    path.write_text(json.dumps(manifest, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", choices=("practice", "scored"), default="scored")
    parser.add_argument("--seconds", type=float, default=2.0)
    parser.add_argument("--s4-seconds", type=float, default=0.7)
    parser.add_argument("--direct-cap", type=int, default=3)
    parser.add_argument("--name", help="new result directory name within this experiment")
    args = parser.parse_args()
    name = args.name or args.dataset
    if Path(name).name != name or name in {".", "..", ""}:
        parser.error("invalid output name")
    if args.seconds <= 0 or args.s4_seconds < 0 or args.direct_cap < 0:
        parser.error("invalid budget")
    out = HERE / name
    if out.exists():
        parser.error(f"output already exists: {out}")
    staging = Path(mkdtemp(prefix=f".{name}-staging-", dir=HERE))
    evaluate_cohort(args.dataset, args, staging)
    finalize_manifest(staging)
    if out.exists():
        raise FileExistsError(out)
    staging.rename(out)


if __name__ == "__main__":
    main()

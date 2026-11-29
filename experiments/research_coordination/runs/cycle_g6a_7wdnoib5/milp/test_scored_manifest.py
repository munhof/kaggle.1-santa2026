import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from run_g6_milp_scored import finalize_manifest


class ManifestTests(unittest.TestCase):
    def test_manifest_checksum_excludes_self(self):
        with TemporaryDirectory(dir=Path(__file__).parent) as directory:
            out = Path(directory)
            (out / "C0.csv").write_text("id,program\n")
            manifest = {"output_sha256": {"manifest.json": "old", "C0.csv": "csv"}, "input_sha256": {}}
            (out / "manifest.json").write_text(json.dumps(manifest))
            finalize_manifest(out)
            final = json.loads((out / "manifest.json").read_text())
            self.assertEqual(final["output_sha256"], {"C0.csv": "csv"})
            self.assertTrue(any(key.endswith("run_g6_milp_scored.py") for key in final["input_sha256"]))

import tempfile, unittest
from pathlib import Path
from runtime import load_checkpoint, save_checkpoint, signature

class RuntimeTests(unittest.TestCase):
    def test_compatibility_and_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'test.json'
            save_checkpoint(p, {'binding':'first','state':{'next':12}})
            self.assertEqual(load_checkpoint(p,'first')['state'],{'next':12})
            with self.assertRaises(ValueError):
                load_checkpoint(p,'second')

    def test_signature(self):
        self.assertEqual(signature({'a':1,'b':2}),signature({'b':2,'a':1}))

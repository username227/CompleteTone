import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
import qualify

class StorageTests(unittest.TestCase):
    def test_integrity_and_refusal(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            old = p / "keep"
            old.write_bytes(b"owner data")
            root = qualify.new_root(p)
            m = qualify.create_bundle(root, 4)
            payload = root / "payload.raw"
            qualify.sequential(payload, m["payload"], 4096)
            qualify.random_reads(payload, m["payload"], 10)
            with payload.open("r+b") as f:
                f.write(b"corrupt")
            with self.assertRaises(RuntimeError):
                qualify.sequential(payload, m["payload"], 4096)
            with self.assertRaises(RuntimeError):
                qualify.random_reads(payload, m["payload"], 128)
            self.assertEqual(old.read_bytes(), b"owner data")
            self.assertNotEqual(root, qualify.new_root(p))
            link = root / "link"
            try:
                link.symlink_to(old)
            except (OSError, NotImplementedError):
                return
            with self.assertRaises(RuntimeError):
                qualify.safe_file(link)

    def test_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            report = p / "report.json"
            args = [sys.executable, str(Path(qualify.__file__)), "--parent", tmp,
                    "--output", str(report), "--access", "test", "--mib", "1",
                    "--files", "10"]
            if shutil.which("ffmpeg"):
                args += ["--ffmpeg", "ffmpeg"]
            subprocess.run(args, check=True)
            raw = report.read_bytes()
            data = json.loads(raw)
            self.assertFalse(data["failures"])
            self.assertIn("concurrent_scan_read", data["cases"])
            self.assertNotEqual(subprocess.run(args).returncode, 0)
            self.assertEqual(raw, report.read_bytes())
if __name__ == "__main__":
    unittest.main()

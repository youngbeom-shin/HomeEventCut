import json
import tempfile
import unittest
from pathlib import Path

from inventory import inventory


class InventoryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.archive = self.base / "archive"
        self.inbox = self.base / "inbox"
        self.out = self.base / "out"
        self.receipts = self.base / "receipts"
        for directory in (self.archive, self.inbox, self.out, self.receipts):
            directory.mkdir()

    def write(self, directory, name, content="x"):
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf8")
        return path

    def snapshot(self):
        return {str(p): (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
                for p in self.base.rglob("*")}

    def test_midnight_duplicate_and_repeatability(self):
        name = "A/v_20300101235950_20300102000010.mp4"
        self.write(self.archive, name)
        self.write(self.inbox, name)
        self.write(self.archive, "B/v_20300101235950_20300102000010.mp4")
        self.write(self.archive, "A/v_20300102000008_20300102000020.MP4")
        before = self.snapshot()
        result = inventory(self.archive, self.inbox)
        self.assertEqual(result, inventory(self.archive, self.inbox))
        self.assertEqual(before, self.snapshot())
        self.assertEqual(len(result["days"]), 4)
        self.assertEqual(result["days"][0]["coverage"], [[86390, 86400]])
        self.assertEqual(result["days"][1]["gaps"], [[20, 86400]])
        self.assertEqual(sum(d["source_bytes"] for d in result["days"]), 4)
        self.assertEqual([i[0] for i in result["issues"]], ["duplicate_interval"])

    def test_untrusted_names_and_links(self):
        path = self.write(self.archive, "A/v_20300101060000_19700101000000.mp4")
        self.write(self.archive, "A/empty.mp4", "")
        self.write(self.archive, "loose.mp4")
        self.write(self.archive, "A/.hidden.mp4")
        (self.archive / "link.mp4").symlink_to(path)
        result = inventory(self.archive)
        self.assertEqual(result["days"], [])
        self.assertEqual([i[0] for i in result["issues"]],
                         ["empty_file", "invalid_timestamp", "missing_camera"])

    def test_receipt_discrepancies(self):
        existing = self.write(self.archive, "A/v_20300101060000_20300101060100.mp4")
        target = str(existing.absolute())
        self.write(self.receipts, "batch.json", json.dumps({
            "published_targets": [target, str(existing.parent / "gone.mp4"), str(self.out)],
            "seal": {"raw": {target: [1, 2, 3, 4]}}
        }))
        self.write(self.receipts, "broken.json", "{")
        report = inventory(self.archive, receipts=self.receipts)
        self.assertEqual([i[0] for i in report["issues"]],
                         ["changed_source", "invalid_receipt", "missing_source", "outside_archive"])
        self.assertNotIn(str(self.base), json.dumps(report))

    def test_manifest(self):
        video = self.write(self.out, "A/2030-01-01.mp4")
        self.write(self.out, "A/2030-01-01.inputs.txt", "clip.mp4\n")
        manifest = self.write(self.out, "A/2030-01-01.manifest.txt",
                              "clip_count=1\noutput_bytes=1\ninputs:\n  clip.mp4\n")
        self.assertEqual(inventory(self.archive, published=self.out)["issues"], [])
        manifest.write_text("clip_count=2\n")
        self.assertEqual(inventory(self.archive, published=self.out)["issues"][0][0],
                         "manifest_mismatch")

    def test_invalid_roots(self):
        with self.assertRaises(ValueError):
            inventory(self.archive, self.archive / "nested")
        with self.assertRaises(ValueError):
            inventory(self.base / "absent")

    def test_generated_video(self):
        import shutil
        import subprocess
        if not shutil.which("ffmpeg"):
            self.skipTest("FFmpeg unavailable")
        folder = self.archive / "A"
        folder.mkdir()
        target = folder / "v_20300101000000_20300101000001.mp4"
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi",
                        "-i", "color=size=64x64:rate=5:duration=1", "-c:v", "mpeg4",
                        str(target)], check=True)
        before = self.snapshot()
        report = inventory(self.archive)
        self.assertEqual(report["days"][0]["coverage"], [[0, 1]])
        self.assertEqual(before, self.snapshot())

    def test_output_types(self):
        self.write(self.out, "A/2030-01-01.mp4")
        self.write(self.out, "A/.2030-01-02.tmp.mp4", "xx")
        self.write(self.out, "A/.hidden.mp4")
        self.write(self.out, "A/pending/v_20300101120000_20300101120500.mp4")
        self.write(self.out, "A/old/v_20300101130000_20300101130500.mp4")
        self.write(self.out, "A/old/unknown.mp4")
        self.write(self.out, "loose.mp4")
        report = inventory(self.archive, published=self.out, pending_dirs=["pending", "old"])
        counts = report["output_types"]
        self.assertEqual(counts["daily"]["files"], 1)
        self.assertEqual(counts["temporary"], {"files": 1, "bytes": 2})
        self.assertEqual(counts["pending"]["files"], 3)
        self.assertEqual(counts["other"]["files"], 1)
        self.assertEqual(report["days"][0]["pending_files"], 2)
        for key in ("files", "bytes"):
            self.assertEqual(sum(v[key] for v in counts.values()), report["totals"]["published"][key])

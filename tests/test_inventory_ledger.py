import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from inventory import inventory
from ledger import ingest


class InventoryLedgerTest(unittest.TestCase):
    def test_duplicate_and_cross_midnight(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "archive"
            camera = archive / "A"
            camera.mkdir(parents=True)
            db = Path(tmp) / "events.sqlite"
            for name in ("a", "b"):
                (camera / f"{name}_20300101235950_20300102000010.mp4").write_bytes(b"sample")
            initial = inventory(archive)
            self.assertEqual(initial["totals"]["archive"]["files"], 2)
            self.assertEqual(initial["issues"][0][0], "duplicate_interval")
            self.assertEqual([d["source_files"] for d in initial["days"]], [2, 0])
            preview = ingest(archive, db, settle=0)
            self.assertFalse(db.exists())
            self.assertEqual(preview, ingest(archive, db, apply=True, settle=0))
            self.assertEqual([r["status"] for r in preview], ["new", "duplicate"])
            ingest(archive, db, apply=True, settle=0)
            with closing(sqlite3.connect(db)) as con:
                self.assertEqual(con.execute("SELECT count(*) FROM sources").fetchone(), (1,))
                self.assertEqual(con.execute("SELECT count(*) FROM jobs").fetchone(), (2,))
            self.assertEqual(inventory(archive), initial)

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from ledger import claim, finish, ingest, register


class LedgerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "recordings"
        self.db = self.root.parent / "local.sqlite"
        self.file = self.put("A/a.mp4", b"one")

    def put(self, name, content):
        file = self.root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(content)
        return file

    def run_scan(self, **kwargs):
        rows = ingest(self.root, self.db, settle=0, **kwargs)
        return [row["status"] for row in rows]

    def counts(self):
        with closing(sqlite3.connect(self.db)) as db:
            return tuple(db.execute("SELECT count(*) FROM " + table).fetchone()[0]
                         for table in ("batches", "sources", "jobs"))

    def test_preview_and_stability(self):
        self.assertEqual(ingest(self.root, self.db)[0]["status"], "waiting")
        self.assertEqual(self.run_scan(), ["new"])
        self.assertFalse(self.db.exists())
        self.run_scan(apply=True)
        snapshot = self.db.read_bytes()
        self.assertEqual(self.run_scan(), ["duplicate"])
        self.assertEqual(self.db.read_bytes(), snapshot)
        self.assertEqual(self.file.read_bytes(), b"one")

    def test_idempotence_and_config(self):
        self.run_scan(apply=True)
        self.put("A/copy.mp4", b"one")
        self.put("B/a.mp4", b"one")
        self.assertEqual(self.run_scan(apply=True), ["duplicate", "duplicate", "new"])
        self.assertEqual(self.counts(), (2, 2, 4))
        self.assertEqual(self.run_scan(apply=True, config="v2"),
                         ["reprocess", "duplicate", "reprocess"])
        self.assertEqual(self.counts(), (3, 2, 8))

    def test_conflicts(self):
        conflict = self.put("A/sub/a.mp4", b"two")
        self.assertEqual(self.run_scan(apply=True), ["review", "review"])
        self.assertEqual(self.counts(), (1, 0, 0))
        conflict.unlink()
        self.run_scan(apply=True)
        self.file.write_bytes(b"two")
        self.assertEqual(self.run_scan(apply=True), ["review"])
        self.assertEqual(self.counts(), (3, 1, 2))

    def test_offline_disk(self):
        self.run_scan(apply=True)
        self.root.rename(self.root.parent / "offline")
        with self.assertRaises(ValueError):
            self.run_scan(apply=True)
        self.root.mkdir()
        self.assertEqual(self.run_scan(apply=True), [])
        self.assertEqual(self.counts(), (1, 1, 2))

    def test_rollback(self):
        self.run_scan(apply=True)
        self.put("B/b.mp4", b"two")

        def interrupt(*args):
            register(*args)
            raise KeyboardInterrupt

        with patch("ledger.register", interrupt), self.assertRaises(KeyboardInterrupt):
            self.run_scan(apply=True)
        self.assertEqual(self.counts(), (1, 1, 2))

    def test_dependencies_and_recovery(self):
        self.run_scan(apply=True)
        with closing(sqlite3.connect(self.db)) as db:
            jid, stage, token = claim(db, 0, lease=5)
            self.assertEqual(stage, "detect")
            self.assertIsNone(claim(db, 4))
        with closing(sqlite3.connect(self.db)) as db:
            retry, _, current = claim(db, 5)
            self.assertEqual(retry, jid)
            with self.assertRaises(ValueError):
                finish(db, jid, token, 6)
            finish(db, jid, current, 6)
            jid, stage, token = claim(db, 7)
            self.assertEqual(stage, "plan")
            finish(db, jid, token, 8)
            self.assertIsNone(claim(db, 9))

    def test_reject_db_inside_media(self):
        with self.assertRaises(ValueError):
            ingest(self.root, self.root / "local.db", apply=True)

    def test_publication_versions(self):
        from ledger import record_publication
        self.run_scan(apply=True)
        with closing(sqlite3.connect(self.db)) as db:
            revisions = [record_publication(db, "A", "2030-01-01", digest)
                         for digest in ("first", "first", "updated", "first")]
            self.assertEqual(revisions, [1, 1, 2, 1])

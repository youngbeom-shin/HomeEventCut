"""Local recording ledger. Preview by default. Never move or remove media."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import time
import uuid
from contextlib import closing

SCHEMA = """
CREATE TABLE IF NOT EXISTS batches (
    id INTEGER PRIMARY KEY, created INTEGER NOT NULL, root TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY, camera TEXT NOT NULL, digest TEXT NOT NULL,
    size INTEGER NOT NULL, UNIQUE(camera, digest)
);
CREATE TABLE IF NOT EXISTS observations (
    batch INTEGER REFERENCES batches, path TEXT, camera TEXT, name TEXT,
    digest TEXT, status TEXT NOT NULL, source INTEGER REFERENCES sources,
    PRIMARY KEY(batch, path)
);
CREATE INDEX IF NOT EXISTS names ON observations(camera, name, source);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY, source INTEGER NOT NULL REFERENCES sources,
    config TEXT NOT NULL, stage TEXT NOT NULL, dependency INTEGER REFERENCES jobs,
    state TEXT NOT NULL DEFAULT 'pending', token TEXT, expires INTEGER,
    UNIQUE(source, config, stage)
);
CREATE TABLE IF NOT EXISTS publications (
    camera TEXT, day TEXT, revision INTEGER, manifest_digest TEXT NOT NULL,
    PRIMARY KEY(camera, day, revision), UNIQUE(camera, day, manifest_digest)
);
"""


def fingerprint(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def stable_digest(path, cutoff):
    before = path.lstat()
    if (not stat.S_ISREG(before.st_mode) or not before.st_size
            or max(before.st_mtime, before.st_ctime) > cutoff):
        return None
    digest = hashlib.sha256()
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(fd, "rb") as stream:
        if fingerprint(os.fstat(fd)) != fingerprint(before):
            return None
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
        if fingerprint(os.fstat(fd)) != fingerprint(before):
            return None
    return digest.hexdigest() if fingerprint(path.lstat()) == fingerprint(before) else None


def scan(root, settle):
    def fail(error):
        raise error

    cutoff = time.time() - settle
    entries = []
    for folder, dirs, names in os.walk(root, onerror=fail):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for name in sorted(names):
            path = Path(folder, name)
            if name.startswith(".") or path.suffix.lower() != ".mp4" or path.is_symlink():
                continue
            rel = path.relative_to(root)
            if len(rel.parts) < 2:
                raise ValueError("MP4 files must be under a camera directory")
            info = fingerprint(path.lstat())
            digest = stable_digest(path, cutoff)
            if fingerprint(path.lstat()) != info:
                raise ValueError("File changed during scan")
            entries.append((rel, digest, info))
    return entries


def register(db, rel, digest, size, config):
    if not digest:
        return "waiting", None
    camera = rel.parts[0]
    conflict = db.execute(
        "SELECT 1 FROM observations WHERE camera=? AND name=? AND digest<>? "
        "AND source IS NOT NULL LIMIT 1", (camera, rel.name, digest)
    ).fetchone()
    if conflict:
        return "review", None
    created = db.execute(
        "INSERT OR IGNORE INTO sources(camera,digest,size) VALUES(?,?,?)",
        (camera, digest, size)
    ).rowcount
    source = db.execute("SELECT id FROM sources WHERE camera=? AND digest=?",
                        (camera, digest)).fetchone()[0]
    dependency = None
    queued = False
    for stage in ("detect", "plan"):
        result = db.execute(
            "INSERT OR IGNORE INTO jobs(source,config,stage,dependency) VALUES(?,?,?,?)",
            (source, config, stage, dependency))
        queued |= bool(result.rowcount)
        dependency = db.execute(
            "SELECT id FROM jobs WHERE source=? AND config=? AND stage=?",
            (source, config, stage)).fetchone()[0]
    return ("new" if created else "reprocess" if queued else "duplicate"), source


def store_batch(db, root, entries, config, root_id):
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript(SCHEMA)
    names = {}
    for rel, digest, _ in entries:
        if digest:
            names.setdefault((rel.parts[0], rel.name), set()).add(digest)
    results = []
    with db:
        db.execute("BEGIN IMMEDIATE")
        batch = db.execute("INSERT INTO batches(created,root) VALUES(?,?)",
                           (int(time.time()), str(root))).lastrowid
        for rel, digest, info in entries:
            if fingerprint((root / rel).lstat()) != info:
                raise ValueError("Source changed during scan. Retry later.")
            if digest and len(names[(rel.parts[0], rel.name)]) > 1:
                status, source = "review", None
            else:
                status, source = register(db, rel, digest, info[2], config)
            db.execute("INSERT INTO observations VALUES(?,?,?,?,?,?,?)",
                       (batch, str(rel), rel.parts[0], rel.name, digest, status, source))
            results.append({"path": str(rel), "status": status})
        if fingerprint(root.stat())[:2] != root_id:
            raise ValueError("Recording root changed during scan")
    return results


def ingest(root, database, *, apply=False, settle=180, config="default"):
    if settle < 0 or not config.strip() or root.is_symlink() or not root.is_dir():
        raise ValueError("Check input directory, settle time and config")
    if database.is_symlink() or database.resolve().is_relative_to(root.resolve()):
        raise ValueError("Use a separate local database outside the media directory")
    root = root.resolve()
    root_id = fingerprint(root.stat())[:2]
    entries = scan(root, settle)
    if not entries:
        return []
    with closing(sqlite3.connect(str(database) if apply else ":memory:")) as db:
        if not apply and database.exists():
            with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as old:
                old.backup(db)
        return store_batch(db, root, entries, config, root_id)


def claim(db, now, lease=300):
    """Claim a ready job or retry an expired one. Tokens fence stale workers."""
    if lease <= 0:
        raise ValueError("Lease must be positive")
    with db:
        db.execute("BEGIN IMMEDIATE")
        job = db.execute(
            "SELECT j.id, j.stage FROM jobs j LEFT JOIN jobs parent ON parent.id=j.dependency "
            "WHERE (j.state='pending' OR (j.state='running' AND j.expires<=?)) "
            "AND (j.dependency IS NULL OR parent.state='done') ORDER BY j.id LIMIT 1",
            (now,)).fetchone()
        if not job:
            return None
        token = uuid.uuid4().hex
        db.execute("UPDATE jobs SET state='running',token=?,expires=? WHERE id=?",
                   (token, now + lease, job[0]))
        return (*job, token)


def finish(db, job_id, token, now):
    with db:
        changed = db.execute(
            "UPDATE jobs SET state='done',token=NULL,expires=NULL "
            "WHERE id=? AND state='running' AND token=? AND expires>?",
            (job_id, token, now)).rowcount
        if not changed:
            raise ValueError("Expired or invalid job token")


def record_publication(db, camera, day, manifest_digest):
    """Register an already verified release, never modify the media itself."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        prior = db.execute(
            "SELECT revision FROM publications WHERE camera=? AND day=? AND manifest_digest=?",
            (camera, day, manifest_digest)).fetchone()
        if prior:
            return prior[0]
        revision = db.execute(
            "SELECT COALESCE(MAX(revision),0)+1 FROM publications WHERE camera=? AND day=?",
            (camera, day)).fetchone()[0]
        db.execute("INSERT INTO publications VALUES(?,?,?,?)",
                   (camera, day, revision, manifest_digest))
        return revision


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--apply", action="store_true", help="Write the local ledger only")
    parser.add_argument("--settle", type=int, default=180, help="Minimum file age in seconds")
    parser.add_argument("--config", default="default", help="Detector configuration version")
    args = parser.parse_args()
    try:
        rows = ingest(args.root, args.db, apply=args.apply, settle=args.settle, config=args.config)
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.error(str(error))
    print(json.dumps({"preview": not args.apply, "entries": rows}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

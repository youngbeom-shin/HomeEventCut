"""Read-only MP4 inventory. All timestamps are camera-local wall time."""
import argparse
import json
import os
import re
from datetime import datetime, timedelta
from pathlib import Path

RANGE = re.compile(r"(?<!\d)(\d{14})_(\d{14})$")
DAY = re.compile(r"\d{4}-\d{2}-\d{2}$")


def files(root, suffix, include_staging=False):
    if not root.is_dir() or root.is_symlink():
        raise ValueError(f"Expected a directory: {root}")

    def fail(error):
        raise error

    for folder, dirs, names in os.walk(root, onerror=fail):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for name in sorted(names):
            path = Path(folder, name)
            visible = not name.startswith(".")
            staging = include_staging and name.lower().endswith(".tmp.mp4")
            if ((visible or staging) and name.lower().endswith(suffix)
                    and not path.is_symlink() and path.is_file()):
                yield path


def intervals(start, end):
    while start < end:
        midnight = datetime.combine(start.date(), datetime.min.time())
        stop = min(end, midnight + timedelta(days=1))
        yield (start.date().isoformat(), int((start - midnight).total_seconds()),
               int((stop - midnight).total_seconds()))
        start = stop


def summarize(ranges):
    coverage, gaps = [], []
    for start, end in sorted(ranges):
        if coverage and start <= coverage[-1][1]:
            coverage[-1][1] = max(coverage[-1][1], end)
        else:
            coverage.append([start, end])
    cursor = 0
    for start, end in coverage:
        if cursor < start:
            gaps.append([cursor, start])
        cursor = end
    if cursor < 86400:
        gaps.append([cursor, 86400])
    return coverage, gaps


def inventory(archive, inbox=None, published=None, receipts=None, pending_dirs=()):
    days, issues, seen = {}, [], {}
    roots = {"archive": archive, "inbox": inbox, "published": published}
    paths = [root.resolve() for root in [*roots.values(), receipts] if root]
    for i, path in enumerate(paths):
        if any(path == p or path in p.parents or p in path.parents for p in paths[:i]):
            raise ValueError("Inventory roots must be disjoint")

    def day(camera, date):
        return days.setdefault((camera, date), {
            "camera": camera, "date": date, "ranges": [], "source_files": 0,
            "pending_files": 0, "pending_bytes": 0,
            "source_bytes": 0, "published_files": 0, "published_bytes": 0,
        })

    originals = {}
    totals = {}
    output_types = {}

    def count_output(category, size):
        entry = output_types.setdefault(category, {"files": 0, "bytes": 0})
        entry["files"] += 1
        entry["bytes"] += size

    for kind, root in roots.items():
        if root is None:
            continue
        totals[kind] = {"files": 0, "bytes": 0}
        for path in files(root, ".mp4", include_staging=kind == "published"):
            rel = path.relative_to(root)
            info = path.stat()
            size = info.st_size
            if kind == "archive":
                originals[rel] = [info.st_dev, info.st_ino, size, info.st_mtime_ns]
            totals[kind]["files"] += 1
            totals[kind]["bytes"] += size
            ref = f"{kind}/{rel.as_posix()}"
            if kind == "published" and path.name.lower().endswith(".tmp.mp4"):
                count_output("temporary", size)
                issues.append(["temporary_output", ref])
                continue
            if len(rel.parts) < 2 or not size:
                if kind == "published":
                    count_output("other", size)
                issues.append(["missing_camera" if size else "empty_file", ref])
                continue
            camera = rel.parts[0]
            if kind == "published":
                if any(part in pending_dirs for part in rel.parts[1:-1]):
                    count_output("pending", size)
                    match = RANGE.search(path.stem)
                    try:
                        if not match:
                            raise ValueError
                        start = datetime.strptime(match.group(1), "%Y%m%d%H%M%S")
                    except ValueError:
                        issues.append(["invalid_pending_timestamp", ref])
                        continue
                    row = day(camera, start.date().isoformat())
                    row["pending_files"] += 1
                    row["pending_bytes"] += size
                    continue
                try:
                    if not DAY.fullmatch(path.stem):
                        raise ValueError
                    date = datetime.strptime(path.stem, "%Y-%m-%d").date()
                except ValueError:
                    count_output("other", size)
                    issues.append(["unclassified_output", ref])
                    continue
                count_output("daily", size)
                row = day(camera, date.isoformat())
                if row["published_files"]:
                    issues.append(["multiple_outputs", ref])
                row["published_files"] += 1
                row["published_bytes"] += size
                # Legacy input lists describe derived clips, not camera originals.
                listing = path.with_suffix(".inputs.txt")
                manifest = path.with_suffix(".manifest.txt")
                if all(p.is_file() and not p.is_symlink() for p in (listing, manifest)):
                    header, marker, body = manifest.read_text(encoding="utf8").partition("\ninputs:\n")
                    fields = dict(line.split("=", 1) for line in header.splitlines() if "=" in line)
                    listed = listing.read_text(encoding="utf8").splitlines()
                    expected = []
                    for line in body.splitlines():
                        if line and not line[0].isspace():
                            break
                        if line.strip().lower().endswith(".mp4"):
                            expected.append(line.strip())
                    if (not marker or not listed or listed != expected
                            or fields.get("clip_count") != str(len(listed))
                            or fields.get("output_bytes") != str(size)):
                        issues.append(["manifest_mismatch", ref])
                else:
                    issues.append(["unverified_output", ref])
                continue

            match = RANGE.search(path.stem)
            try:
                if not match:
                    raise ValueError
                start, end = (datetime.strptime(s, "%Y%m%d%H%M%S") for s in match.groups())
                if end <= start or end - start > timedelta(days=1):
                    raise ValueError
            except ValueError:
                issues.append(["invalid_timestamp", ref])
                continue
            key = camera, start, end
            if key in seen:
                issues.append(["duplicate_interval", ref, seen[key]])
            else:
                seen[key] = ref
            row = day(camera, start.date().isoformat())
            row["source_files"] += 1
            row["source_bytes"] += size
            for date, low, high in intervals(start, end):
                day(camera, date)["ranges"].append((low, high))

    if receipts:
        for receipt in files(receipts, ".json"):
            label = receipt.relative_to(receipts).as_posix()
            try:
                data = json.loads(receipt.read_text(encoding="utf8"))
                targets = data["published_targets"]
                if not isinstance(targets, list) or not all(isinstance(t, str) for t in targets):
                    raise ValueError
            except (ValueError, TypeError, KeyError):
                issues.append(["invalid_receipt", label])
                continue
            for target in targets:
                path = Path(target)
                if not path.is_absolute() or not path.is_relative_to(archive.absolute()) or ".." in path.parts:
                    issues.append(["outside_archive", label])
                    continue
                rel = path.relative_to(archive.absolute())
                if rel not in originals:
                    issues.append(["missing_source", label, str(rel)])
                    continue
                try:
                    identity = data["seal"]["raw"][target]
                except (KeyError, TypeError):
                    issues.append(["unverified_source", label, str(rel)])
                else:
                    if identity != originals[rel]:
                        issues.append(["changed_source", label, str(rel)])

    rows = []
    for key in sorted(days):
        row = days[key]
        row["coverage"], row["gaps"] = summarize(row.pop("ranges"))
        rows.append(row)
    return {"totals": totals, "output_types": output_types,
            "days": rows, "issues": sorted(issues)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("archive", "inbox", "published", "receipts"):
        parser.add_argument("--" + name, type=Path, required=name == "archive")
    parser.add_argument("--pending-dir", dest="pending_dirs", action="append", default=[],
                        help="Pending clip folder name under each camera (repeatable)")
    args = parser.parse_args()
    try:
        report = inventory(**vars(args))
    except (ValueError, OSError) as error:
        parser.error(str(error))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

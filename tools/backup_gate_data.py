#!/usr/bin/env python3
"""Backup and restore utility for the live gate registry data directory."""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import sqlite3
import sys
import uuid
from datetime import datetime, timedelta, timezone

TOOLS_DIR = pathlib.Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import server  # noqa: E402

BANGKOK_TZ = timezone(timedelta(hours=7))
DB_CANDIDATES = ("khonkaen.db", "gate.db")


def _find_db_file(folder: pathlib.Path) -> pathlib.Path | None:
    for name in DB_CANDIDATES:
        p = folder / name
        if p.is_file():
            return p
    return None


def _sidecar_names_for(db_name: str) -> set[str]:
    return {db_name, f"{db_name}-wal", f"{db_name}-shm", f"{db_name}-journal"}


def _now_stamp() -> str:
    return datetime.now(BANGKOK_TZ).strftime("%Y%m%d_%H%M%S")


def _now_iso() -> str:
    return datetime.now(BANGKOK_TZ).isoformat(timespec="seconds")


def check_db_integrity(db_path: pathlib.Path) -> str:
    """Run PRAGMA integrity_check on a SQLite database file."""
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    try:
        row = conn.execute("PRAGMA integrity_check").fetchone()
        res = row[0] if row else "unknown"
    finally:
        conn.close()
    if res != "ok":
        raise RuntimeError(f"SQLite integrity_check failed for {db_path}: {res}")
    return res


def _read_db_counts(db_path: pathlib.Path) -> dict[str, int]:
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    try:
        tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        counts: dict[str, int] = {}
        for tbl in ("unit", "gate", "fault", "proposal", "account", "khaeng_setting"):
            if tbl in tables:
                counts[tbl] = int(conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0])
        return counts
    finally:
        conn.close()


def backup_gate_data(
    data_dir: pathlib.Path, backup_dir: pathlib.Path
) -> dict[str, object]:
    """Create a consistent SQLite snapshot + full file backup of data_dir."""
    data_dir = pathlib.Path(data_dir).resolve()
    backup_dir = pathlib.Path(backup_dir).resolve()
    if not data_dir.is_dir():
        raise FileNotFoundError(f"Data directory not found: {data_dir}")
    src_db = _find_db_file(data_dir)
    if src_db is None:
        raise FileNotFoundError(f"Database file not found in {data_dir} (expected khonkaen.db)")
    if backup_dir.exists() and any(backup_dir.iterdir()):
        raise FileExistsError(f"Backup target already exists and is not empty: {backup_dir}")

    db_name = src_db.name
    sidecars = _sidecar_names_for(db_name)
    backup_dir.mkdir(parents=True, exist_ok=True)
    dst_db = backup_dir / db_name

    src_conn = sqlite3.connect(str(src_db), timeout=30.0)
    dst_conn = sqlite3.connect(str(dst_db), timeout=30.0)
    try:
        src_conn.backup(dst_conn)
        dst_conn.commit()
    finally:
        dst_conn.close()
        src_conn.close()

    integrity = check_db_integrity(dst_db)
    copied_items: list[str] = [db_name]

    for entry in sorted(data_dir.iterdir(), key=lambda p: p.name):
        if entry.name in sidecars:
            continue
        target = backup_dir / entry.name
        if entry.is_dir():
            shutil.copytree(entry, target)
        else:
            shutil.copy2(entry, target)
        copied_items.append(entry.name)

    counts = _read_db_counts(dst_db)
    manifest = {
        "created_at": _now_iso(),
        "source_dir": str(data_dir),
        "backup_dir": str(backup_dir),
        "db_filename": db_name,
        "db_integrity": integrity,
        "counts": counts,
        "items": copied_items,
    }
    (backup_dir / "backup_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest


def restore_gate_data(
    backup_dir: pathlib.Path, data_dir: pathlib.Path
) -> dict[str, object]:
    """Verify backup integrity and atomically restore data_dir from backup_dir."""
    backup_dir = pathlib.Path(backup_dir).resolve()
    data_dir = pathlib.Path(data_dir).resolve()
    if not backup_dir.is_dir():
        raise FileNotFoundError(f"Backup directory not found: {backup_dir}")
    src_db = _find_db_file(backup_dir)
    if src_db is None:
        raise FileNotFoundError(f"Backup database not found in {backup_dir}")

    db_name = src_db.name
    skip_restore = {"backup_manifest.json", f"{db_name}-wal", f"{db_name}-shm", f"{db_name}-journal"}
    check_db_integrity(src_db)
    data_dir.parent.mkdir(parents=True, exist_ok=True)

    staging_dir = data_dir.parent / f".restore-staging-{uuid.uuid4().hex[:8]}"
    staging_dir.mkdir(parents=True, exist_ok=False)
    previous_saved_at: pathlib.Path | None = None

    try:
        for entry in sorted(backup_dir.iterdir(), key=lambda p: p.name):
            if entry.name in skip_restore:
                continue
            target = staging_dir / entry.name
            if entry.is_dir():
                shutil.copytree(entry, target)
            else:
                shutil.copy2(entry, target)

        integrity = check_db_integrity(staging_dir / db_name)
        counts = _read_db_counts(staging_dir / db_name)

        if data_dir.exists():
            previous_saved_at = data_dir.parent / f"{data_dir.name}.before-restore-{_now_stamp()}"
            os.replace(str(data_dir), str(previous_saved_at))

        try:
            os.replace(str(staging_dir), str(data_dir))
        except Exception:
            if previous_saved_at and previous_saved_at.exists() and not data_dir.exists():
                os.replace(str(previous_saved_at), str(data_dir))
            raise
    except Exception:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise

    return {
        "restored_at": _now_iso(),
        "backup_dir": str(backup_dir),
        "data_dir": str(data_dir),
        "previous_saved_at": str(previous_saved_at) if previous_saved_at else None,
        "db_integrity": integrity,
        "counts": counts,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Backup and restore gate registry data directory")
    sub = parser.add_subparsers(dest="command", required=True)

    p_bak = sub.add_parser("backup", help="Create a verified backup of khonkaen.db and media folders")
    p_bak.add_argument(
        "--data-dir",
        type=pathlib.Path,
        default=server.default_data_dir(),
        help="Live data directory (default: repo data/)",
    )
    p_bak.add_argument(
        "--out-dir",
        type=pathlib.Path,
        default=None,
        help="Destination folder for this backup (default: <data-dir>/../gate-backup-YYYYMMDD_HHMMSS)",
    )

    p_res = sub.add_parser("restore", help="Verify and restore data directory from a backup folder")
    p_res.add_argument(
        "--backup-dir",
        type=pathlib.Path,
        required=True,
        help="Path to the backup directory created by 'backup'",
    )
    p_res.add_argument(
        "--data-dir",
        type=pathlib.Path,
        default=server.default_data_dir(),
        help="Target data directory to restore into",
    )
    p_res.add_argument(
        "--yes",
        action="store_true",
        help="Confirm replacing existing target data directory without prompt",
    )

    args = parser.parse_args(argv)
    if args.command == "backup":
        out_dir = args.out_dir
        if out_dir is None:
            out_dir = pathlib.Path(args.data_dir).resolve().parent / f"gate-backup-{_now_stamp()}"
        result = backup_gate_data(args.data_dir, out_dir)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    if args.command == "restore":
        target = pathlib.Path(args.data_dir).resolve()
        if target.exists() and not args.yes:
            ans = input(
                f"Restore from {args.backup_dir} will replace {target} (saving previous copy alongside). Type YES to continue: "
            ).strip()
            if ans != "YES":
                print("Cancelled.")
                return 1
        result = restore_gate_data(args.backup_dir, target)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())

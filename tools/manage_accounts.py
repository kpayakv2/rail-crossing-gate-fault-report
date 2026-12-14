#!/usr/bin/env python3
"""Admin CLI for managing web accounts/passwords and protected registry fields (km, retire)."""

from __future__ import annotations

import argparse
import getpass
import json
import pathlib
import re
import sqlite3
import sys
from typing import Callable

TOOLS_DIR = pathlib.Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import init_db  # noqa: E402
import parse_line_report  # noqa: E402
import server  # noqa: E402


def _connect(db_path: pathlib.Path) -> sqlite3.Connection:
    db_path = pathlib.Path(db_path).resolve()
    if not db_path.is_file():
        raise FileNotFoundError(f"Database file not found: {db_path}")
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    now_str = server.now_iso()
    init_db.migrate_db(conn, now_str=now_str)
    init_db.ensure_default_accounts(conn, updated_at=now_str)
    conn.commit()
    return conn


def list_accounts(db_path: pathlib.Path) -> list[dict[str, object]]:
    conn = _connect(db_path)
    try:
        rows = conn.execute(
            """
            SELECT username, role, khaeng, display_name,
                   CASE WHEN COALESCE(password_hash, '') <> '' THEN 1 ELSE 0 END AS has_password,
                   updated_at
            FROM account
            ORDER BY CASE role WHEN 'hq' THEN 9 ELSE 1 END, id
            """
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def set_passwords_interactive(
    db_path: pathlib.Path,
    usernames: list[str] | None = None,
    prompt_fn: Callable[[str], str] = getpass.getpass,
) -> list[str]:
    """Prompt securely (without echo) and store PBKDF2 password hashes in DB."""
    conn = _connect(db_path)
    try:
        rows = conn.execute("SELECT username, display_name FROM account ORDER BY id").fetchall()
        by_user = {r["username"]: r["display_name"] for r in rows}
        targets = usernames if usernames else [r["username"] for r in rows]
        for u in targets:
            if u not in by_user:
                raise ValueError(f"Unknown username: {u}")

        updated: list[str] = []
        for u in targets:
            disp = by_user[u]
            pw1 = prompt_fn(f"New password for {u} ({disp}): ")
            if not pw1 or not pw1.strip():
                raise ValueError(f"Password cannot be empty for {u}")
            pw2 = prompt_fn(f"Confirm password for {u} ({disp}): ")
            if pw1 != pw2:
                raise ValueError(f"Passwords do not match for {u}")
            server.set_account_password(conn, u, pw1)
            updated.append(u)
        conn.commit()
        return updated
    finally:
        conn.close()


def _parse_km_meters(km_text: str) -> tuple[str, float]:
    cleaned = re.sub(r"\s+", "", parse_line_report.to_arabic(km_text))
    cleaned = re.sub(r"^(?:กม\.?)+", "", cleaned)
    m = re.fullmatch(r"(\d+)\+(\d+(?:\.\d+)?)", cleaned)
    if not m:
        raise ValueError(f"Invalid KM format: {km_text}")
    meters = round(int(m.group(1)) * 1000.0 + float(m.group(2)), 2)
    return cleaned, meters


def fix_gate_km(
    db_path: pathlib.Path,
    gate_id: int,
    new_km: str,
    reason: str,
    confirmed_by: str = "กาน (Admin CLI)",
) -> dict[str, object]:
    """Admin-only KM correction with registry_history audit trail."""
    new_km_clean, meters = _parse_km_meters(new_km)
    if not reason.strip():
        raise ValueError("Reason is required")

    conn = _connect(db_path)
    try:
        gate = conn.execute("SELECT * FROM gate WHERE id = ?", (int(gate_id),)).fetchone()
        if gate is None:
            raise ValueError(f"Gate id={gate_id} not found")
        old_km = str(gate["km"])
        now_str = server.now_iso()
        with conn:
            conn.execute(
                "UPDATE gate SET km = ?, km_meters = ? WHERE id = ?",
                (new_km_clean, meters, int(gate_id)),
            )
            conn.execute(
                """
                INSERT INTO registry_history (
                    gate_id, proposal_id, change_kind, field_name, old_value, new_value,
                    source_date, source_label, reason, confirmed_by, confirmed_at, account_username
                ) VALUES (?, NULL, 'admin_fix_km', 'km', ?, ?, ?, 'admin_cli', ?, ?, ?, 'admin')
                """,
                (
                    int(gate_id),
                    old_km,
                    new_km_clean,
                    now_str[:10],
                    reason.strip(),
                    confirmed_by.strip(),
                    now_str,
                ),
            )
        return {
            "gate_id": int(gate_id),
            "khaeng": gate["khaeng"],
            "old_km": old_km,
            "new_km": new_km_clean,
            "km_meters": meters,
        }
    finally:
        conn.close()


def retire_gate(
    db_path: pathlib.Path,
    gate_id: int,
    reason: str,
    confirmed_by: str = "กาน (Admin CLI)",
) -> dict[str, object]:
    """Admin-only gate retirement (is_active=0, gate_status='ยกเลิกแล้ว')."""
    if not reason.strip():
        raise ValueError("Reason is required")

    conn = _connect(db_path)
    try:
        gate = conn.execute("SELECT * FROM gate WHERE id = ?", (int(gate_id),)).fetchone()
        if gate is None:
            raise ValueError(f"Gate id={gate_id} not found")
        open_fault = conn.execute(
            "SELECT id, report_telegram FROM fault WHERE gate_id = ? AND cancel_telegram IS NULL",
            (int(gate_id),),
        ).fetchone()
        if open_fault is not None:
            raise ValueError(
                f"Cannot retire gate id={gate_id}: open fault id={open_fault['id']} must be closed first"
            )

        now_str = server.now_iso()
        old_status = str(gate["gate_status"])
        old_active = str(gate["is_active"])
        with conn:
            conn.execute(
                "UPDATE gate SET is_active = 0, gate_status = 'ยกเลิกแล้ว' WHERE id = ?",
                (int(gate_id),),
            )
            conn.execute(
                """
                INSERT INTO registry_history (
                    gate_id, proposal_id, change_kind, field_name, old_value, new_value,
                    source_date, source_label, reason, confirmed_by, confirmed_at, account_username
                ) VALUES (?, NULL, 'admin_retire', 'gate_status', ?, 'ยกเลิกแล้ว', ?, 'admin_cli', ?, ?, ?, 'admin')
                """,
                (
                    int(gate_id),
                    f"{old_status} (is_active={old_active})",
                    now_str[:10],
                    reason.strip(),
                    confirmed_by.strip(),
                    now_str,
                ),
            )
        return {
            "gate_id": int(gate_id),
            "khaeng": gate["khaeng"],
            "km": gate["km"],
            "is_active": 0,
            "gate_status": "ยกเลิกแล้ว",
        }
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    default_db = server.default_data_dir() / "khonkaen.db"
    parser = argparse.ArgumentParser(description="Manage web accounts and protected gate fields")
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="List accounts and whether a password is set")
    p_list.add_argument("--db", type=pathlib.Path, default=default_db)

    p_pw = sub.add_parser("set-passwords", help="Interactively set passwords via hidden prompt")
    p_pw.add_argument("--db", type=pathlib.Path, default=default_db)
    p_pw.add_argument(
        "--usernames",
        default="",
        help="Comma-separated usernames (default: all accounts)",
    )

    p_km = sub.add_parser("fix-km", help="Admin-only KM correction with registry_history log")
    p_km.add_argument("--db", type=pathlib.Path, default=default_db)
    p_km.add_argument("--gate-id", type=int, required=True)
    p_km.add_argument("--new-km", required=True)
    p_km.add_argument("--reason", required=True)
    p_km.add_argument("--confirmed-by", default="กาน (Admin CLI)")

    p_ret = sub.add_parser("retire-gate", help="Admin-only mark a gate as ยกเลิกแล้ว (is_active=0)")
    p_ret.add_argument("--db", type=pathlib.Path, default=default_db)
    p_ret.add_argument("--gate-id", type=int, required=True)
    p_ret.add_argument("--reason", required=True)
    p_ret.add_argument("--confirmed-by", default="กาน (Admin CLI)")

    args = parser.parse_args(argv)
    if args.command == "list":
        print(json.dumps(list_accounts(args.db), ensure_ascii=False, indent=2))
        return 0
    if args.command == "set-passwords":
        names = [x.strip() for x in args.usernames.split(",") if x.strip()] if args.usernames else None
        updated = set_passwords_interactive(args.db, usernames=names)
        print(json.dumps({"updated_usernames": updated}, ensure_ascii=False, indent=2))
        return 0
    if args.command == "fix-km":
        res = fix_gate_km(
            args.db,
            gate_id=args.gate_id,
            new_km=args.new_km,
            reason=args.reason,
            confirmed_by=args.confirmed_by,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    if args.command == "retire-gate":
        res = retire_gate(
            args.db,
            gate_id=args.gate_id,
            reason=args.reason,
            confirmed_by=args.confirmed_by,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Drive a disposable instance of the gate fault web app for verification.

Never touches the live service (port 8000, C:\\gate-data). Every run lives in
%TEMP%\\gate-verify\\<run_id>\\ with data/ (scratch, removed by stop) and
evidence/ (kept). Test passwords are random per run and stored only in
<run>/credentials.json.

    python .claude/skills/verify-gate-web/scripts/verify_gate.py launch [--four-khaengs] [--port N]
    python .claude/skills/verify-gate-web/scripts/verify_gate.py doctor
    python .claude/skills/verify-gate-web/scripts/verify_gate.py api GET /api/faults --as khonkaen --save faults-before
    python .claude/skills/verify-gate-web/scripts/verify_gate.py api POST /api/faults --as khonkaen --json-file body.json
    python .claude/skills/verify-gate-web/scripts/verify_gate.py db "SELECT id, gate_id FROM fault" --save rows
    python .claude/skills/verify-gate-web/scripts/verify_gate.py creds
    python .claude/skills/verify-gate-web/scripts/verify_gate.py stop

`--run <dir>` selects a run; the default is the newest run in %TEMP%\\gate-verify.
"""

from __future__ import annotations

import argparse
import datetime as dt
import http.cookiejar
import json
import os
import pathlib
import secrets
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request

REPO = pathlib.Path(__file__).resolve().parents[4]
TOOLS = REPO / "tools"
LIVE_PORT = 8000
LIVE_DATA_DIR = pathlib.Path(r"C:\gate-data") if os.name == "nt" else pathlib.Path.home() / "gate-data"
RUNS_ROOT = pathlib.Path(os.environ.get("TEMP") or os.environ.get("TMPDIR") or "/tmp") / "gate-verify"
DEFAULT_PORT = 8020

for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8")
    except AttributeError:
        pass


def die(msg: str, code: int = 1) -> None:
    print(f"[FAIL] {msg}", file=sys.stderr)
    sys.exit(code)


def git_rev() -> str:
    try:
        out = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=10)
        rev = out.stdout.strip() or "unknown"
        dirty = subprocess.run(["git", "-C", str(REPO), "status", "--porcelain"], capture_output=True, text=True, timeout=20).stdout.strip()
        return rev + ("+dirty" if dirty else "")
    except Exception:
        return "unknown"


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) != 0


def pid_alive(pid: int) -> bool:
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True)
        return str(pid) in out.stdout
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def pid_owning_port(port: int) -> int | None:
    if os.name != "nt":
        return None
    out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True).stdout
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[1].endswith(f":{port}") and parts[3] == "LISTENING":
            return int(parts[4])
    return None


def resolve_run(run: str | None) -> pathlib.Path:
    if run:
        p = pathlib.Path(run)
        if not (p / "state.json").is_file():
            die(f"ไม่พบ state.json ใน {p}")
        return p
    runs = sorted((d for d in RUNS_ROOT.glob("*") if (d / "state.json").is_file()), key=lambda d: d.stat().st_mtime)
    if not runs:
        die(f"ยังไม่มีรันใน {RUNS_ROOT} ให้เรียก launch ก่อน")
    return runs[-1]


def load_state(run_dir: pathlib.Path) -> dict:
    return json.loads((run_dir / "state.json").read_text(encoding="utf-8"))


def http_json(url: str, method: str = "GET", body: dict | None = None, opener=None, timeout: float = 15.0) -> tuple[int, object]:
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json; charset=utf-8")
    op = opener or urllib.request.build_opener()
    try:
        with op.open(req, timeout=timeout) as resp:
            raw = resp.read()
            status = resp.status
    except urllib.error.HTTPError as e:
        raw = e.read()
        status = e.code
    try:
        return status, json.loads(raw.decode("utf-8"))
    except Exception:
        return status, raw.decode("utf-8", errors="replace")


def cmd_launch(args: argparse.Namespace) -> None:
    sys.path.insert(0, str(TOOLS))
    import server  # noqa: E402

    port = args.port
    if port == LIVE_PORT:
        die("พอร์ต 8000 เป็นของเว็บจริง ห้ามใช้สำหรับการทดสอบ")
    if port is None:
        port = DEFAULT_PORT
        while not port_free(port):
            port += 1
    elif not port_free(port):
        die(f"พอร์ต {port} มีโปรเซสอื่นใช้อยู่ เลือกพอร์ตอื่นหรือเรียก stop ของรันเดิม")

    run_id = dt.datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2)
    run_dir = RUNS_ROOT / run_id
    data_dir = run_dir / "data"
    evidence = run_dir / "evidence"
    data_dir.mkdir(parents=True)
    evidence.mkdir()
    if data_dir.resolve() == LIVE_DATA_DIR.resolve():
        die("data dir ชี้ไปที่ข้อมูลจริง")

    # 1) seed DB from repo seed (same path the server takes on an empty data dir)
    ctx = server.AppContext(root=REPO, data_dir=data_dir, channel_secret="", internal_secret="")
    db_path = ctx.db_path
    # 2) optional 4 new khaengs
    if args.four_khaengs:
        import import_khaengs  # noqa: E402
        added = import_khaengs.import_into_existing_db(db_path, live_since=dt.date.today().isoformat())
        print(f"[OK] นำเข้า 4 แขวง: {added}")
    # 3) one random test password per run, for every default account
    password = "verify-" + secrets.token_urlsafe(12)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        users = [r["username"] for r in conn.execute("SELECT username FROM account ORDER BY id")]
        for u in users:
            server.set_account_password(conn, u, password)
        conn.commit()
    finally:
        conn.close()
    (run_dir / "credentials.json").write_text(json.dumps({"password": password, "usernames": users}, ensure_ascii=False, indent=2), encoding="utf-8")

    # 4) start server detached; empty LINE/internal secrets so nothing real can authenticate to it
    env = dict(os.environ)
    env.update({
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUNBUFFERED": "1",
        "GATE_DATA_DIR": str(data_dir),
        "LINE_CHANNEL_SECRET": "",
        "GATE_INTERNAL_SECRET": "",
    })
    log = open(run_dir / "server.log", "w", encoding="utf-8")
    kwargs: dict = {"cwd": str(REPO), "env": env, "stdout": log, "stderr": subprocess.STDOUT, "stdin": subprocess.DEVNULL}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW
    else:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(
        [sys.executable, str(TOOLS / "server.py"), "--host", "127.0.0.1", "--port", str(port), "--data-dir", str(data_dir)],
        **kwargs,
    )
    state = {
        "run_id": run_id,
        "pid": proc.pid,
        "port": port,
        "url": f"http://127.0.0.1:{port}",
        "data_dir": str(data_dir),
        "db_path": str(db_path),
        "evidence_dir": str(evidence),
        "four_khaengs": bool(args.four_khaengs),
        "git_rev": git_rev(),
        "started_at": dt.datetime.now().isoformat(timespec="seconds"),
    }
    (run_dir / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    # 5) ready = health answers AND login works AND bootstrap loads
    deadline = time.time() + 60
    last = ""
    while time.time() < deadline:
        if proc.poll() is not None:
            die(f"server ปิดตัวเอง (exit {proc.returncode}) ดู {run_dir / 'server.log'}")
        try:
            st, body = http_json(state["url"] + "/api/health", timeout=3)
            if st == 200 and isinstance(body, dict) and body.get("ok"):
                opener = login(state, run_dir, users[0])
                st2, boot = http_json(state["url"] + "/api/bootstrap", opener=opener)
                if st2 == 200:
                    print(f"[READY] {state['url']}  run={run_dir}")
                    print(f"        health={json.dumps(body['counts'], ensure_ascii=False)}")
                    print(f"        evidence -> {evidence}")
                    print(f"        รหัสผ่านทดสอบอยู่ใน {run_dir / 'credentials.json'} (อย่าคัดลอกลงแชตหรือรีโป)")
                    if args.wait:
                        sys.stdout.flush()
                        try:
                            proc.wait()
                        finally:
                            log.close()
                    return
                last = f"bootstrap {st2}"
        except Exception as e:  # noqa: BLE001
            last = repr(e)
        time.sleep(0.5)
    die(f"ไม่พร้อมใน 60 วินาที ({last}) ดู {run_dir / 'server.log'}")


def login(state: dict, run_dir: pathlib.Path, username: str):
    creds = json.loads((run_dir / "credentials.json").read_text(encoding="utf-8"))
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    st, body = http_json(state["url"] + "/api/auth/login", "POST", {"username": username, "password": creds["password"]}, opener=opener)
    if st != 200:
        die(f"ล็อกอิน {username} ไม่ผ่าน: {st} {body}")
    return opener


def cmd_doctor(args: argparse.Namespace) -> None:
    run_dir = resolve_run(args.run)
    state = load_state(run_dir)
    problems: list[str] = []
    print(f"run      {run_dir}")
    print(f"url      {state['url']}  pid={state['pid']}")
    if state["port"] == LIVE_PORT or pathlib.Path(state["data_dir"]).resolve() == LIVE_DATA_DIR.resolve():
        problems.append("รันนี้ชี้ไปที่เว็บจริง")
    if not pid_alive(state["pid"]):
        problems.append("โปรเซส server ของรันนี้ไม่ทำงานแล้ว")
    owner = pid_owning_port(state["port"])
    if owner is not None and owner != state["pid"]:
        problems.append(f"พอร์ต {state['port']} เป็นของ PID {owner} ไม่ใช่ของรันนี้")
    log_text = (run_dir / "server.log").read_text(encoding="utf-8", errors="replace")
    if state["db_path"] not in log_text:
        problems.append("server.log ไม่ได้ระบุว่าใช้ฐานข้อมูลของรันนี้")
    try:
        st, body = http_json(state["url"] + "/api/health", timeout=3)
        print(f"health   {st} {json.dumps(body, ensure_ascii=False)}")
        if st != 200:
            problems.append("health ไม่ตอบ 200")
        st, me = http_json(state["url"] + "/api/auth/me", timeout=3)
        if st != 200 or not isinstance(me, dict) or not me.get("accounts"):
            problems.append("auth/me ไม่คืนรายชื่อบัญชี")
    except Exception as e:  # noqa: BLE001
        problems.append(f"เชื่อมต่อไม่ได้: {e!r}")
    rev = git_rev()
    print(f"code     launched={state['git_rev']} now={rev}")
    if rev != state["git_rev"]:
        print("[WARN] โค้ดเปลี่ยนหลัง launch: server ยังรันโค้ดเก่า ให้ stop แล้ว launch ใหม่ก่อนพิสูจน์")
    if problems:
        for p in problems:
            print(f"[FAIL] {p}")
        sys.exit(1)
    print("[OK] รันนี้พร้อมให้ขับ")


def cmd_api(args: argparse.Namespace) -> None:
    run_dir = resolve_run(args.run)
    state = load_state(run_dir)
    opener = login(state, run_dir, args.as_user) if args.as_user else None
    body = None
    if args.json_file:
        body = json.loads(pathlib.Path(args.json_file).read_text(encoding="utf-8"))
    elif args.json:
        body = json.loads(args.json)
    path = args.path
    if ":" in path or "Program Files" in path:
        die(f"path ถูก Git Bash แปลงเป็น {path!r}: ส่งแบบไม่มี / นำหน้า เช่น api/faults หรือรันจาก PowerShell")
    if not path.startswith("/"):
        path = "/" + path
    st, resp = http_json(state["url"] + path, args.method.upper(), body, opener=opener)
    out = {"request": {"method": args.method.upper(), "path": path, "as": args.as_user, "body": body}, "status": st, "response": resp}
    text = json.dumps(out, ensure_ascii=False, indent=2)
    print(text)
    if args.save:
        dest = pathlib.Path(state["evidence_dir"]) / f"{args.save}.json"
        dest.write_text(text, encoding="utf-8")
        print(f"[SAVED] {dest}")
    if args.expect is not None and st != args.expect:
        die(f"คาด {args.expect} ได้ {st}")


def cmd_db(args: argparse.Namespace) -> None:
    run_dir = resolve_run(args.run)
    state = load_state(run_dir)
    uri = pathlib.Path(state["db_path"]).resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = [dict(r) for r in conn.execute(args.sql)]
    finally:
        conn.close()
    text = json.dumps({"sql": args.sql, "rows": rows}, ensure_ascii=False, indent=2)
    print(text)
    if args.save:
        dest = pathlib.Path(state["evidence_dir"]) / f"{args.save}.json"
        dest.write_text(text, encoding="utf-8")
        print(f"[SAVED] {dest}")


def cmd_creds(args: argparse.Namespace) -> None:
    run_dir = resolve_run(args.run)
    print(run_dir / "credentials.json")


def cmd_stop(args: argparse.Namespace) -> None:
    run_dir = resolve_run(args.run)
    state = load_state(run_dir)
    pid = int(state["pid"])
    if pid_alive(pid):
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
        else:
            os.kill(pid, 15)
        for _ in range(20):
            if not pid_alive(pid):
                break
            time.sleep(0.25)
    if pid_alive(pid):
        die(f"หยุด PID {pid} ไม่ได้")
    data_dir = pathlib.Path(state["data_dir"])
    if data_dir.resolve() == LIVE_DATA_DIR.resolve() or RUNS_ROOT.resolve() not in data_dir.resolve().parents:
        die(f"ไม่ลบ {data_dir}: อยู่นอก {RUNS_ROOT}")
    import shutil
    shutil.rmtree(data_dir, ignore_errors=True)
    (run_dir / "credentials.json").unlink(missing_ok=True)
    state["stopped_at"] = dt.datetime.now().isoformat(timespec="seconds")
    (run_dir / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    evidence = sorted(p.name for p in pathlib.Path(state["evidence_dir"]).glob("*"))
    print(f"[STOPPED] pid {pid}; ลบ {data_dir} แล้ว")
    print(f"[KEPT] {state['evidence_dir']} ({len(evidence)} ไฟล์): {', '.join(evidence) or '-'}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("launch")
    s.add_argument("--port", type=int, default=None)
    s.add_argument("--four-khaengs", action="store_true", help="นำเข้าทะเบียนร่าง ลำชี นครสวรรค์ ลำปาง แก่งคอย เหมือนเว็บจริง")
    s.add_argument("--wait", action="store_true", help="ค้างโปรเซสไว้จนเซิร์ฟเวอร์ถูกหยุด (สำหรับรันแบบ daemon ใน Antigravity)")
    s.set_defaults(fn=cmd_launch)

    for name, fn in (("doctor", cmd_doctor), ("creds", cmd_creds), ("stop", cmd_stop)):
        s = sub.add_parser(name)
        s.add_argument("--run", default=None)
        s.set_defaults(fn=fn)

    s = sub.add_parser("api")
    s.add_argument("method")
    s.add_argument("path")
    s.add_argument("--as", dest="as_user", default=None, help="ชื่อบัญชี เช่น khonkaen, hq, superuser")
    s.add_argument("--json", default=None)
    s.add_argument("--json-file", default=None)
    s.add_argument("--save", default=None, help="ชื่อไฟล์หลักฐาน (ไม่ต้องใส่ .json)")
    s.add_argument("--expect", type=int, default=None, help="HTTP status ที่ต้องได้")
    s.add_argument("--run", default=None)
    s.set_defaults(fn=cmd_api)

    s = sub.add_parser("db")
    s.add_argument("sql")
    s.add_argument("--save", default=None)
    s.add_argument("--run", default=None)
    s.set_defaults(fn=cmd_db)

    args = p.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()

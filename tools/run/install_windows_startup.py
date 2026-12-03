#!/usr/bin/env python3
"""ติดตั้ง/ถอนการติดตั้งการเปิดเว็บเครื่องกั้นถนนและ Cloudflare Tunnel อัตโนมัติเมื่อเข้า Windows"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

RUN_DIR = pathlib.Path(__file__).resolve().parent
if str(RUN_DIR) not in sys.path:
    sys.path.insert(0, str(RUN_DIR))

import gate_supervisor as gs


def default_startup_cmd_path(environ: dict[str, str] | None = None) -> pathlib.Path:
    env = os.environ if environ is None else environ
    appdata = str(env.get("APPDATA", "")).strip()
    if appdata:
        return (
            pathlib.Path(appdata)
            / "Microsoft"
            / "Windows"
            / "Start Menu"
            / "Programs"
            / "Startup"
            / "start-gate-services.cmd"
        )
    return pathlib.Path.home() / "start-gate-services.cmd"


def default_waiter_py_path(data_dir: pathlib.Path) -> pathlib.Path:
    return data_dir / "run-gate-startup.py"


def render_waiter_script(
    supervisor_path: pathlib.Path,
    pythonw_path: pathlib.Path,
    data_dir: pathlib.Path,
    port: int = 8000,
    max_wait_seconds: int = 300,
    poll_interval: float = 3.0,
) -> str:
    """สร้างสคริปต์ Python รอไดรฟ์ Google Drive (G:) พร้อมแล้วค่อยเปิด gate_supervisor.py start"""
    sup_json = json.dumps(str(supervisor_path), ensure_ascii=True)
    pyw_json = json.dumps(str(pythonw_path), ensure_ascii=True)
    data_json = json.dumps(str(data_dir), ensure_ascii=True)
    log_json = json.dumps(str(data_dir / "logs" / "startup.log"), ensure_ascii=True)

    return f'''#!/usr/bin/env python3
"""Auto-generated Windows login launcher for Rail Crossing Gate services."""

from __future__ import annotations

import datetime as dt
import pathlib
import subprocess
import time

SUPERVISOR_PATH = pathlib.Path({sup_json})
PYTHONW_PATH = pathlib.Path({pyw_json})
DATA_DIR = pathlib.Path({data_json})
LOG_PATH = pathlib.Path({log_json})
PORT = {int(port)}
MAX_WAIT_SECONDS = {int(max_wait_seconds)}
POLL_INTERVAL = {float(poll_interval)}
TZ_BKK = dt.timezone(dt.timedelta(hours=7))


def log(msg: str) -> None:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    ts = dt.datetime.now(TZ_BKK).isoformat(timespec="seconds")
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(f"[{{ts}}] {{msg}}\\n")


def main() -> int:
    log("Windows startup launcher started; waiting for repo path on G:")
    deadline = time.monotonic() + MAX_WAIT_SECONDS
    while not SUPERVISOR_PATH.is_file():
        if time.monotonic() >= deadline:
            log(f"[ERROR] Timed out after {{MAX_WAIT_SECONDS}}s waiting for {{SUPERVISOR_PATH}}")
            return 1
        time.sleep(POLL_INTERVAL)

    log("Repo available; launching gate_supervisor.py run")
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    subprocess.Popen(
        [
            str(PYTHONW_PATH),
            str(SUPERVISOR_PATH),
            "run",
            "--port",
            str(PORT),
            "--data-dir",
            str(DATA_DIR),
        ],
        cwd=str(SUPERVISOR_PATH.parent.parent.parent),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=creationflags,
    )
    log("Startup launch completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


def render_startup_cmd(pythonw_path: pathlib.Path, waiter_py_path: pathlib.Path) -> str:
    """สร้างไฟล์ .cmd ในโฟลเดอร์ Startup ด้วย ASCII ล้วนเพื่อไม่ให้ติดปัญหา codepage ภาษาไทย"""
    pyw_str = str(pythonw_path)
    waiter_str = str(waiter_py_path)
    try:
        pyw_str.encode("ascii")
        waiter_str.encode("ascii")
    except UnicodeEncodeError as exc:
        raise ValueError(f"พาธในไฟล์ Startup .cmd ต้องเป็น ASCII ล้วน: {exc}") from exc

    return f'@echo off\r\nstart "" /B "{pyw_str}" "{waiter_str}"\r\n'


def install_startup(
    data_dir: pathlib.Path,
    startup_cmd_path: pathlib.Path,
    waiter_py_path: pathlib.Path,
    supervisor_path: pathlib.Path | None = None,
    pythonw_path: pathlib.Path | None = None,
    port: int = 8000,
) -> tuple[pathlib.Path, pathlib.Path]:
    sup_path = supervisor_path or (RUN_DIR / "gate_supervisor.py")
    pyw_path = pythonw_path or gs.find_python_exe(gui=True)

    waiter_py_path.parent.mkdir(parents=True, exist_ok=True)
    waiter_py_path.write_text(
        render_waiter_script(
            supervisor_path=sup_path,
            pythonw_path=pyw_path,
            data_dir=data_dir,
            port=port,
        ),
        encoding="utf-8",
    )

    startup_cmd_path.parent.mkdir(parents=True, exist_ok=True)
    cmd_text = render_startup_cmd(pyw_path, waiter_py_path)
    startup_cmd_path.write_bytes(cmd_text.encode("ascii"))
    return startup_cmd_path, waiter_py_path


def uninstall_startup(
    startup_cmd_path: pathlib.Path,
    waiter_py_path: pathlib.Path,
) -> list[pathlib.Path]:
    removed: list[pathlib.Path] = []
    for p in (startup_cmd_path, waiter_py_path):
        if p.exists():
            p.unlink()
            removed.append(p)
    return removed


def main() -> int:
    parser = argparse.ArgumentParser(description="ติดตั้งเปิดเว็บเครื่องกั้นถนนอัตโนมัติพร้อม Windows")
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--startup-cmd", default=None)
    parser.add_argument("--waiter-py", default=None)
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--uninstall", action="store_true")
    args = parser.parse_args()

    data_dir = pathlib.Path(args.data_dir).expanduser() if args.data_dir else gs.default_data_dir()
    startup_cmd = (
        pathlib.Path(args.startup_cmd).expanduser()
        if args.startup_cmd
        else default_startup_cmd_path()
    )
    waiter_py = (
        pathlib.Path(args.waiter_py).expanduser()
        if args.waiter_py
        else default_waiter_py_path(data_dir)
    )

    if args.status:
        print(f"startup_cmd : {'EXISTS' if startup_cmd.is_file() else 'MISSING'} ({startup_cmd})")
        print(f"waiter_py   : {'EXISTS' if waiter_py.is_file() else 'MISSING'} ({waiter_py})")
        return 0 if (startup_cmd.is_file() and waiter_py.is_file()) else 1

    if args.uninstall:
        removed = uninstall_startup(startup_cmd, waiter_py)
        print(f"[OK] ลบไฟล์แล้ว {len(removed)} ไฟล์")
        return 0

    cmd_path, waiter_path = install_startup(
        data_dir=data_dir,
        startup_cmd_path=startup_cmd,
        waiter_py_path=waiter_py,
        port=args.port,
    )
    print(f"[OK] ติดตั้งเปิดอัตโนมัติพร้อม Windows เรียบร้อย")
    print(f"     Startup CMD : {cmd_path}")
    print(f"     Waiter PY   : {waiter_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

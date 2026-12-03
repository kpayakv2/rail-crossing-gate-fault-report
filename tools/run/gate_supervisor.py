#!/usr/bin/env python3
"""ตัวจัดการและเฝ้าระวังบริการเครื่องกั้นถนน (tools/server.py และ cloudflared) โดยไม่เก็บค่าลับในรีโป"""

from __future__ import annotations

import argparse
import base64
import ctypes
import datetime as dt
import json
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
TZ_BKK = dt.timezone(dt.timedelta(hours=7))
BACKOFF_SECONDS = (3, 5, 10, 30)
MAX_LOG_BYTES = 5 * 1024 * 1024

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
DETACHED_PROCESS = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)


def now_iso() -> str:
    return dt.datetime.now(TZ_BKK).isoformat(timespec="seconds")


def default_data_dir(environ: dict[str, str] | None = None) -> pathlib.Path:
    """โฟลเดอร์เก็บข้อมูลและ log นอกรีโป/Google Drive (ค่าเริ่มต้น C:\\gate-data)"""
    env = os.environ if environ is None else environ
    env_dir = env.get("GATE_DATA_DIR", "").strip()
    if env_dir:
        return pathlib.Path(env_dir).expanduser()
    if os.name == "nt":
        return pathlib.Path(r"C:\gate-data")
    return pathlib.Path.home() / "gate-data"


def logs_dir(data_dir: pathlib.Path) -> pathlib.Path:
    return data_dir / "logs"


def state_file_path(data_dir: pathlib.Path) -> pathlib.Path:
    return logs_dir(data_dir) / "supervisor.json"


def stop_flag_path(data_dir: pathlib.Path) -> pathlib.Path:
    return logs_dir(data_dir) / "stop.flag"


def parse_dotenv(env_path: pathlib.Path) -> dict[str, str]:
    """อ่านไฟล์ .env แบบ KEY=VALUE โดยไม่แก้ไข os.environ"""
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values
    for raw_line in env_path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key:
            values[key] = val
    return values


def resolve_secret(
    name: str,
    data_dir: pathlib.Path,
    vault_roots: list[pathlib.Path] | None = None,
    environ: dict[str, str] | None = None,
) -> str | None:
    """ค้นหาค่าลับจาก env -> <data_dir>/secrets/.env -> <data_dir>/secrets/<name> -> OpenBot vault"""
    env = os.environ if environ is None else environ
    direct = str(env.get(name, "")).strip()
    if direct:
        return direct

    secrets_dir = data_dir / "secrets"
    dotenv_val = parse_dotenv(secrets_dir / ".env").get(name, "").strip()
    if dotenv_val:
        return dotenv_val

    raw_secret_file = secrets_dir / name
    if raw_secret_file.is_file():
        val = raw_secret_file.read_text(encoding="utf-8-sig").strip()
        if val:
            return val

    roots: list[pathlib.Path] = []
    if vault_roots is not None:
        roots.extend(vault_roots)
    else:
        gate_vault = str(env.get("GATE_VAULT_DIR", "")).strip()
        if gate_vault:
            roots.append(pathlib.Path(gate_vault).expanduser())
        appdata = str(env.get("APPDATA", "")).strip()
        if appdata:
            roots.append(pathlib.Path(appdata) / "OpenBot" / "agent-api-keys" / ".vault")

    candidates: list[pathlib.Path] = []
    for root in roots:
        if not root.is_dir():
            continue
        direct_candidate = root / name
        if direct_candidate.is_file():
            candidates.append(direct_candidate)
        candidates.extend(p for p in root.glob(f"*/{name}") if p.is_file())

    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for candidate in candidates:
        val = candidate.read_text(encoding="utf-8-sig").strip()
        if val:
            return val
    return None


def find_python_exe(gui: bool = False) -> pathlib.Path:
    """หา python.exe หรือ pythonw.exe ข้าง interpreter ที่กำลังรันอยู่"""
    exe = pathlib.Path(sys.executable)
    if os.name == "nt":
        target = "pythonw.exe" if gui else "python.exe"
        sibling = exe.with_name(target)
        if sibling.is_file():
            return sibling
    return exe


def find_cloudflared_exe(environ: dict[str, str] | None = None) -> pathlib.Path | None:
    """หาไฟล์ cloudflared.exe จาก env, PATH หรือตำแหน่งติดตั้งมาตรฐาน"""
    env = os.environ if environ is None else environ
    override = str(env.get("CLOUDFLARED_EXE", "")).strip()
    if override:
        p = pathlib.Path(override).expanduser()
        if p.is_file():
            return p

    in_path = shutil.which("cloudflared")
    if in_path:
        return pathlib.Path(in_path)

    candidates: list[pathlib.Path] = []
    if os.name == "nt":
        localappdata = str(env.get("LOCALAPPDATA", "")).strip()
        if localappdata:
            candidates.append(pathlib.Path(localappdata) / "cloudflared" / "cloudflared.exe")
        candidates.append(pathlib.Path(r"C:\Program Files\cloudflared\cloudflared.exe"))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def rotate_log_if_needed(log_path: pathlib.Path, max_bytes: int = MAX_LOG_BYTES) -> None:
    """หมุนไฟล์ log เมื่อขนาดเกินกำหนดเพื่อไม่ให้โตไม่จำกัด"""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    if not log_path.is_file():
        return
    if log_path.stat().st_size < max_bytes:
        return
    backup = log_path.with_name(log_path.stem + ".1" + log_path.suffix)
    if backup.exists():
        backup.unlink()
    log_path.replace(backup)


def append_log(log_path: pathlib.Path, message: str) -> None:
    rotate_log_if_needed(log_path)
    with log_path.open("a", encoding="utf-8") as f:
        f.write(f"[{now_iso()}] {message}\n")


def read_state(data_dir: pathlib.Path) -> dict[str, Any] | None:
    path = state_file_path(data_dir)
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def write_state(data_dir: pathlib.Path, state: dict[str, Any]) -> None:
    path = state_file_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def clear_state(data_dir: pathlib.Path) -> None:
    path = state_file_path(data_dir)
    if path.exists():
        path.unlink()


def write_stop_flag(data_dir: pathlib.Path) -> pathlib.Path:
    flag = stop_flag_path(data_dir)
    flag.parent.mkdir(parents=True, exist_ok=True)
    flag.write_text(now_iso(), encoding="utf-8")
    return flag


def clear_stop_flag(data_dir: pathlib.Path) -> None:
    flag = stop_flag_path(data_dir)
    if flag.exists():
        flag.unlink()


def has_stop_flag(data_dir: pathlib.Path) -> bool:
    return stop_flag_path(data_dir).is_file()


def is_pid_alive(pid: int | None) -> bool:
    """ตรวจว่าโปรเซส PID ยังทำงานอยู่หรือไม่"""
    if not pid or pid <= 0:
        return False
    if os.name == "nt":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(int(pid), 0)
    except OSError:
        return False
    return True


def get_process_cmdline(pid: int) -> str:
    """ดึง command line ของ PID บน Windows เพื่อยืนยันตัวตนโปรเซส"""
    if os.name != "nt":
        return ""
    try:
        ps_script = (
            "[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false); "
            f"(Get-CimInstance Win32_Process -Filter 'ProcessId={int(pid)}' "
            "-ErrorAction SilentlyContinue).CommandLine"
        )
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            creationflags=CREATE_NO_WINDOW,
        )
        return (res.stdout or "").strip()
    except Exception:
        return ""


def is_supervisor_running(data_dir: pathlib.Path) -> tuple[bool, dict[str, Any] | None]:
    state = read_state(data_dir)
    if not state:
        return False, None
    sup_pid = state.get("supervisor_pid")
    if not is_pid_alive(sup_pid):
        return False, state
    if int(sup_pid) == os.getpid():
        return True, state
    cmdline = get_process_cmdline(int(sup_pid))
    if cmdline and "gate_supervisor.py" not in cmdline:
        return False, state
    return True, state


def terminate_pid(pid: int | None, timeout: float = 3.0) -> None:
    """สั่งปิดโปรเซสอย่างสุภาพก่อน แล้วค่อยบังคับปิดเมื่อเกินเวลา"""
    if not pid or not is_pid_alive(pid):
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(int(pid)), "/T"],
            capture_output=True,
            creationflags=CREATE_NO_WINDOW,
        )
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not is_pid_alive(pid):
                return
            time.sleep(0.2)
        if is_pid_alive(pid):
            subprocess.run(
                ["taskkill", "/PID", str(int(pid)), "/T", "/F"],
                capture_output=True,
                creationflags=CREATE_NO_WINDOW,
            )
        return

    try:
        os.kill(int(pid), signal.SIGTERM)
    except OSError:
        return
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not is_pid_alive(pid):
            return
        time.sleep(0.2)
    if is_pid_alive(pid):
        try:
            os.kill(int(pid), signal.SIGKILL)
        except OSError:
            pass


def probe_http_status(url: str, timeout: float = 2.0) -> int | None:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return int(resp.status)
    except urllib.error.HTTPError as exc:
        return int(exc.code)
    except Exception:
        return None


def _build_child_spec(name: str, port: int, data_dir: pathlib.Path) -> dict[str, Any] | None:
    if name == "server":
        python_exe = find_python_exe(gui=False)
        env = os.environ.copy()
        line_secret = resolve_secret("LINE_CHANNEL_SECRET", data_dir)
        if line_secret:
            env["LINE_CHANNEL_SECRET"] = line_secret
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
        env["GATE_DATA_DIR"] = str(data_dir)
        return {
            "name": "server",
            "cmd": [
                str(python_exe),
                str(ROOT / "tools" / "server.py"),
                "--port",
                str(port),
                "--data-dir",
                str(data_dir),
            ],
            "cwd": str(ROOT),
            "env": env,
            "log_path": logs_dir(data_dir) / "server.log",
            "state_key": "server_pid",
        }

    if name == "tunnel":
        cf_exe = find_cloudflared_exe()
        if not cf_exe:
            return None
        env = os.environ.copy()
        tunnel_token = resolve_secret("TUNNEL_TOKEN", data_dir) or resolve_secret(
            "CLOUDFLARE_TUNNEL_TOKEN_GATE", data_dir
        )
        if tunnel_token:
            env["TUNNEL_TOKEN"] = tunnel_token
        return {
            "name": "tunnel",
            "cmd": [str(cf_exe), "tunnel", "--no-autoupdate", "run"],
            "cwd": str(ROOT),
            "env": env,
            "log_path": logs_dir(data_dir) / "cloudflared.log",
            "state_key": "tunnel_pid",
        }
    return None


def _sync_state(
    data_dir: pathlib.Path,
    port: int,
    started_at: str,
    children: dict[str, dict[str, Any]],
) -> None:
    state: dict[str, Any] = {
        "supervisor_pid": os.getpid(),
        "server_pid": None,
        "tunnel_pid": None,
        "started_at": started_at,
        "updated_at": now_iso(),
        "port": port,
        "data_dir": str(data_dir),
    }
    for slot in children.values():
        proc = slot.get("proc")
        if proc is not None and proc.poll() is None:
            state[slot["state_key"]] = proc.pid
    write_state(data_dir, state)


def run_supervisor(port: int, data_dir: pathlib.Path, only: str = "both") -> int:
    """รันลูปเฝ้าระวัง server และ cloudflared พร้อมรีสตาร์ตอัตโนมัติเมื่อหลุด"""
    sup_log = logs_dir(data_dir) / "supervisor.log"
    running, existing = is_supervisor_running(data_dir)
    if running and existing and existing.get("supervisor_pid") != os.getpid():
        append_log(sup_log, f"พบ supervisor เดิมทำงานอยู่แล้ว (PID {existing.get('supervisor_pid')}) ข้ามการเปิดซ้ำ")
        return 0

    clear_stop_flag(data_dir)
    started_at = now_iso()
    stop_requested = False

    def _on_signal(_signum: int, _frame: Any) -> None:
        nonlocal stop_requested
        stop_requested = True

    signal.signal(signal.SIGINT, _on_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _on_signal)

    targets = ["server", "tunnel"] if only == "both" else [only]
    children: dict[str, dict[str, Any]] = {}
    for target in targets:
        spec = _build_child_spec(target, port, data_dir)
        if spec is None:
            append_log(sup_log, f"[WARN] ไม่พบไฟล์รันของ {target} (ข้าม)")
            continue
        if target == "tunnel" and not spec["env"].get("TUNNEL_TOKEN"):
            cf_cfg = pathlib.Path.home() / ".cloudflared" / "config.yml"
            if not cf_cfg.is_file():
                append_log(sup_log, "[WARN] ไม่พบ TUNNEL_TOKEN หรือ CLOUDFLARE_TUNNEL_TOKEN_GATE และไม่พบ config.yml")
        children[target] = {
            **spec,
            "proc": None,
            "log_file": None,
            "started_mono": 0.0,
            "next_start_mono": 0.0,
            "failures": 0,
        }

    append_log(sup_log, f"เริ่ม supervisor (PID {os.getpid()}, port={port}, only={only}, data_dir={data_dir})")
    _sync_state(data_dir, port, started_at, children)

    try:
        while not stop_requested and not has_stop_flag(data_dir):
            now_mono = time.monotonic()
            state_dirty = False

            for name, slot in children.items():
                proc = slot["proc"]
                if proc is not None:
                    rc = proc.poll()
                    if rc is not None:
                        uptime = now_mono - slot["started_mono"]
                        if slot["log_file"] is not None:
                            slot["log_file"].close()
                            slot["log_file"] = None
                        slot["proc"] = None
                        if uptime >= 60.0:
                            slot["failures"] = 1
                        else:
                            slot["failures"] += 1
                        delay = BACKOFF_SECONDS[min(slot["failures"] - 1, len(BACKOFF_SECONDS) - 1)]
                        slot["next_start_mono"] = now_mono + delay
                        append_log(
                            sup_log,
                            f"[RESTART] {name} หยุดทำงาน (exit={rc}, uptime={uptime:.1f}s) จะเปิดใหม่ใน {delay}s",
                        )
                        state_dirty = True

                if slot["proc"] is None and now_mono >= slot["next_start_mono"]:
                    spec = _build_child_spec(name, port, data_dir) or slot
                    slot["cmd"] = spec["cmd"]
                    slot["env"] = spec["env"]
                    rotate_log_if_needed(slot["log_path"])
                    log_file = slot["log_path"].open("ab")
                    kwargs: dict[str, Any] = {
                        "cwd": slot["cwd"],
                        "env": slot["env"],
                        "stdin": subprocess.DEVNULL,
                        "stdout": log_file,
                        "stderr": subprocess.STDOUT,
                    }
                    if os.name == "nt":
                        kwargs["creationflags"] = CREATE_NO_WINDOW
                    proc = subprocess.Popen(slot["cmd"], **kwargs)
                    slot["proc"] = proc
                    slot["log_file"] = log_file
                    slot["started_mono"] = time.monotonic()
                    append_log(sup_log, f"[START] {name} PID={proc.pid}")
                    state_dirty = True

            if state_dirty:
                _sync_state(data_dir, port, started_at, children)

            time.sleep(1.0)
    finally:
        append_log(sup_log, "กำลังหยุดบริการทั้งหมด...")
        for name, slot in children.items():
            proc = slot.get("proc")
            if proc is not None and proc.poll() is None:
                append_log(sup_log, f"[STOP] ปิด {name} PID={proc.pid}")
                terminate_pid(proc.pid)
            if slot.get("log_file") is not None:
                slot["log_file"].close()
                slot["log_file"] = None
        clear_state(data_dir)
        clear_stop_flag(data_dir)
        append_log(sup_log, "หยุด supervisor เรียบร้อย")

    return 0


def _build_powershell_encoded_command(script: str) -> str:
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


def _spawn_detached_windows(cmd: list[str], cwd: pathlib.Path) -> bool:
    """เปิดโปรเซสผ่าน Win32_Process.Create เพื่อแยกออกจาก Windows Job Object ของ shell ผู้เรียก"""
    ps_script = (
        "$res = Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
        "-Arguments @{ CommandLine = $env:GATE_SPAWN_CMD; CurrentDirectory = $env:GATE_SPAWN_CWD }; "
        "if ($null -eq $res -or [int]$res.ReturnValue -ne 0) { exit 1 }"
    )
    env = os.environ.copy()
    env["GATE_SPAWN_CMD"] = subprocess.list2cmdline(cmd)
    env["GATE_SPAWN_CWD"] = str(cwd)
    try:
        res = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-EncodedCommand",
                _build_powershell_encoded_command(ps_script),
            ],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            creationflags=CREATE_NO_WINDOW,
        )
        return res.returncode == 0
    except Exception:
        return False


def start_detached(port: int, data_dir: pathlib.Path, only: str = "both") -> int:
    running, state = is_supervisor_running(data_dir)
    if running and state:
        print(f"[OK] กำลังทำงานอยู่แล้ว (supervisor PID={state.get('supervisor_pid')})")
        return status_command(port, data_dir)

    clear_stop_flag(data_dir)
    logs_dir(data_dir).mkdir(parents=True, exist_ok=True)
    pythonw = find_python_exe(gui=True)
    cmd = [
        str(pythonw),
        str(pathlib.Path(__file__).resolve()),
        "run",
        "--port",
        str(port),
        "--data-dir",
        str(data_dir),
        "--only",
        only,
    ]
    spawned = False
    if os.name == "nt":
        spawned = _spawn_detached_windows(cmd, ROOT)
    if not spawned:
        kwargs: dict[str, Any] = {
            "cwd": str(ROOT),
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "close_fds": True,
        }
        if os.name == "nt":
            kwargs["creationflags"] = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
        else:
            kwargs["start_new_session"] = True
        subprocess.Popen(cmd, **kwargs)

    need_server = only in ("both", "server")
    need_tunnel = only in ("both", "tunnel") and find_cloudflared_exe() is not None
    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline:
        cur_running, cur_state = is_supervisor_running(data_dir)
        if cur_running and cur_state:
            server_ok = (not need_server) or (
                is_pid_alive(cur_state.get("server_pid"))
                and probe_http_status(f"http://127.0.0.1:{port}/api/bootstrap") == 200
            )
            tunnel_ok = (not need_tunnel) or is_pid_alive(cur_state.get("tunnel_pid"))
            if server_ok and tunnel_ok:
                print(f"[OK] เปิดบริการแบบเบื้องหลังสำเร็จ (port={port})")
                return status_command(port, data_dir)
        time.sleep(0.5)

    print("[WARN] ส่งคำสั่งเปิดบริการแล้ว แต่ยังไม่พร้อมภายใน 15 วินาที โปรดตรวจ log ใน", logs_dir(data_dir))
    return status_command(port, data_dir)


def stop_command(data_dir: pathlib.Path) -> int:
    state = read_state(data_dir)
    if not state:
        print("[OK] ไม่พบสถานะ supervisor ที่กำลังทำงาน")
        clear_stop_flag(data_dir)
        return 0

    write_stop_flag(data_dir)
    sup_pid = state.get("supervisor_pid")
    deadline = time.monotonic() + 4.0
    while time.monotonic() < deadline:
        if not is_pid_alive(sup_pid):
            break
        time.sleep(0.25)

    for key in ("server_pid", "tunnel_pid", "supervisor_pid"):
        pid = state.get(key)
        if is_pid_alive(pid):
            terminate_pid(pid)

    clear_state(data_dir)
    clear_stop_flag(data_dir)
    print("[OK] หยุด supervisor, server และ cloudflared เรียบร้อยแล้ว")
    return 0


def status_command(port: int, data_dir: pathlib.Path) -> int:
    running, state = is_supervisor_running(data_dir)
    sup_pid = state.get("supervisor_pid") if state else None
    srv_pid = state.get("server_pid") if state else None
    tun_pid = state.get("tunnel_pid") if state else None
    http_code = probe_http_status(f"http://127.0.0.1:{port}/api/bootstrap")

    print(f"data_dir   : {data_dir}")
    print(f"logs_dir   : {logs_dir(data_dir)}")
    print(f"supervisor : {'ALIVE' if running else 'STOPPED'} (PID={sup_pid})")
    print(f"server     : {'ALIVE' if is_pid_alive(srv_pid) else 'STOPPED'} (PID={srv_pid})")
    print(f"tunnel     : {'ALIVE' if is_pid_alive(tun_pid) else 'STOPPED'} (PID={tun_pid})")
    print(f"http_local : {http_code if http_code is not None else 'UNREACHABLE'} (http://127.0.0.1:{port}/api/bootstrap)")
    if state and state.get("started_at"):
        print(f"started_at : {state.get('started_at')}")
    return 0 if (running and http_code == 200) else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="จัดการบริการเว็บเครื่องกั้นถนนและ Cloudflare Tunnel")
    sub = parser.add_subparsers(dest="command", required=True)

    for cmd_name in ("run", "start", "restart"):
        p = sub.add_parser(cmd_name)
        p.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
        p.add_argument("--data-dir", default=None)
        p.add_argument("--only", choices=("both", "server", "tunnel"), default="both")

    p_stop = sub.add_parser("stop")
    p_stop.add_argument("--data-dir", default=None)

    p_status = sub.add_parser("status")
    p_status.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    p_status.add_argument("--data-dir", default=None)

    args = parser.parse_args()
    data_dir = pathlib.Path(args.data_dir).expanduser() if args.data_dir else default_data_dir()

    if args.command == "run":
        return run_supervisor(port=args.port, data_dir=data_dir, only=args.only)
    if args.command == "start":
        return start_detached(port=args.port, data_dir=data_dir, only=args.only)
    if args.command == "stop":
        return stop_command(data_dir=data_dir)
    if args.command == "restart":
        stop_command(data_dir=data_dir)
        return start_detached(port=args.port, data_dir=data_dir, only=args.only)
    if args.command == "status":
        return status_command(port=args.port, data_dir=data_dir)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

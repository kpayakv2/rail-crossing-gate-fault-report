#!/usr/bin/env python3
"""ชุดทดสอบตัวจัดการบริการและตัวติดตั้ง Windows Startup (Issue #23)"""

from __future__ import annotations

import ast
import base64
import pathlib
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
RUN_DIR = ROOT / "tools" / "run"
if str(RUN_DIR) not in sys.path:
    sys.path.insert(0, str(RUN_DIR))

import gate_supervisor as gs
import install_windows_startup as iws


class TestGateSupervisor(unittest.TestCase):
    def test_01_resolve_secret_priority_and_vault_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            data_dir = root / "gate-data"
            secrets_dir = data_dir / "secrets"
            secrets_dir.mkdir(parents=True)

            vault_root = root / "vault"
            old_agent = vault_root / "agent-old"
            new_agent = vault_root / "agent-new"
            old_agent.mkdir(parents=True)
            new_agent.mkdir(parents=True)

            (old_agent / "LINE_CHANNEL_SECRET").write_text("from-vault-old\n", encoding="utf-8")
            time.sleep(0.02)
            (new_agent / "LINE_CHANNEL_SECRET").write_text("from-vault-new\n", encoding="utf-8")

            # 4) Vault fallback picks newest matching file
            self.assertEqual(
                gs.resolve_secret("LINE_CHANNEL_SECRET", data_dir, vault_roots=[vault_root], environ={}),
                "from-vault-new",
            )

            # 3) <data_dir>/secrets/<name> overrides vault
            (secrets_dir / "LINE_CHANNEL_SECRET").write_text("from-raw-file\n", encoding="utf-8")
            self.assertEqual(
                gs.resolve_secret("LINE_CHANNEL_SECRET", data_dir, vault_roots=[vault_root], environ={}),
                "from-raw-file",
            )

            # 2) <data_dir>/secrets/.env overrides raw secret file
            (secrets_dir / ".env").write_text('LINE_CHANNEL_SECRET="from-dotenv"\n', encoding="utf-8")
            self.assertEqual(
                gs.resolve_secret("LINE_CHANNEL_SECRET", data_dir, vault_roots=[vault_root], environ={}),
                "from-dotenv",
            )

            # 1) environ overrides everything
            self.assertEqual(
                gs.resolve_secret(
                    "LINE_CHANNEL_SECRET",
                    data_dir,
                    vault_roots=[vault_root],
                    environ={"LINE_CHANNEL_SECRET": "from-env"},
                ),
                "from-env",
            )

            # Missing returns None
            self.assertIsNone(
                gs.resolve_secret("NON_EXISTENT_SECRET", data_dir, vault_roots=[vault_root], environ={})
            )

    def test_02_find_cloudflared_exe_honors_env_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_exe = pathlib.Path(tmp) / "cloudflared.exe"
            fake_exe.write_bytes(b"")
            found = gs.find_cloudflared_exe(environ={"CLOUDFLARED_EXE": str(fake_exe)})
            self.assertEqual(found, fake_exe)

    def test_03_install_and_uninstall_windows_startup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            data_dir = root / "gate-data"
            startup_cmd = root / "Startup" / "start-gate-services.cmd"
            waiter_py = data_dir / "run-gate-startup.py"
            fake_pyw = root / "Python312" / "pythonw.exe"
            fake_sup = root / "โฟลเดอร์ไทย" / "tools" / "run" / "gate_supervisor.py"

            cmd_path, waiter_path = iws.install_startup(
                data_dir=data_dir,
                startup_cmd_path=startup_cmd,
                waiter_py_path=waiter_py,
                supervisor_path=fake_sup,
                pythonw_path=fake_pyw,
                port=8010,
            )

            self.assertTrue(cmd_path.is_file())
            self.assertTrue(waiter_path.is_file())

            # Startup .cmd must be 100% pure ASCII
            cmd_bytes = cmd_path.read_bytes()
            cmd_text = cmd_bytes.decode("ascii")
            self.assertIn(str(fake_pyw), cmd_text)
            self.assertIn(str(waiter_py), cmd_text)

            # Waiter Python script must parse cleanly and preserve Thai supervisor path
            waiter_text = waiter_path.read_text(encoding="utf-8")
            ast.parse(waiter_text)
            self.assertIn("8010", waiter_text)
            self.assertIn('"run"', waiter_text)
            namespace: dict[str, object] = {}
            exec(compile(waiter_text, str(waiter_path), "exec"), namespace)
            self.assertEqual(namespace["SUPERVISOR_PATH"], fake_sup)

            removed = iws.uninstall_startup(cmd_path, waiter_path)
            self.assertEqual(len(removed), 2)
            self.assertFalse(cmd_path.exists())
            self.assertFalse(waiter_path.exists())

    def test_05_powershell_encoded_command_roundtrip_utf16le(self) -> None:
        sample = 'Write-Output "สวัสดี"'
        encoded = gs._build_powershell_encoded_command(sample)
        decoded = base64.b64decode(encoded.encode("ascii")).decode("utf-16-le")
        self.assertEqual(decoded, sample)

    def test_04_state_and_stop_flag_helpers_and_log_rotation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = pathlib.Path(tmp) / "gate-data"
            self.assertFalse(gs.has_stop_flag(data_dir))
            gs.write_stop_flag(data_dir)
            self.assertTrue(gs.has_stop_flag(data_dir))
            gs.clear_stop_flag(data_dir)
            self.assertFalse(gs.has_stop_flag(data_dir))

            state = {"supervisor_pid": 12345, "server_pid": 23456, "tunnel_pid": 34567, "port": 8000}
            gs.write_state(data_dir, state)
            self.assertEqual(gs.read_state(data_dir), state)
            gs.clear_state(data_dir)
            self.assertIsNone(gs.read_state(data_dir))

            log_path = gs.logs_dir(data_dir) / "test.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.write_bytes(b"x" * 100)
            gs.rotate_log_if_needed(log_path, max_bytes=50)
            self.assertFalse(log_path.exists())
            self.assertTrue((gs.logs_dir(data_dir) / "test.1.log").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)

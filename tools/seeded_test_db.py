"""ฐานตั้งต้นสำหรับเทสต์: สร้างครั้งเดียวต่อการรัน แล้วแต่ละข้อใช้สำเนาของตัวเอง"""

from __future__ import annotations

import atexit
import pathlib
import shutil
import tempfile

import server as srv

_template: pathlib.Path | None = None


def copy_to(db_path: pathlib.Path) -> None:
    global _template
    if _template is None:
        tmp = tempfile.TemporaryDirectory()
        atexit.register(tmp.cleanup)
        base = pathlib.Path(tmp.name)
        srv.AppContext(db_path=base / "seed.db", images_dir=base / "img", channel_secret="x", internal_secret="y")
        _template = base / "seed.db"
    shutil.copy(_template, db_path)

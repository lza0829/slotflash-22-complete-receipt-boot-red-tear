"""测试基建：每个用例一个独立临时库，app 走真实 ASGI TestClient。

在导入 app 之前钉死 SLOTFLASH_DB，确保整套路由/服务/事件/重放都打到临时库。
"""
from __future__ import annotations
import os
import tempfile

import pytest

# 必须在 import app 之前设置：config.py 在导入时读取该环境变量
_TMP = tempfile.mkdtemp(prefix="slotflash-test-")
os.environ["SLOTFLASH_DB"] = os.path.join(_TMP, "test.db")

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.db import connect, init_schema  # noqa: E402
from app.seed import seed_if_empty  # noqa: E402
from app.config import DB_PATH  # noqa: E402


def _reset_db() -> None:
    if DB_PATH.exists():
        DB_PATH.unlink()
    conn = connect()
    init_schema(conn)
    conn.close()
    seed_if_empty()


@pytest.fixture()
def client():
    _reset_db()
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def fresh_conn():
    """只读直连，用于断言后的库态核对。"""
    _reset_db()
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()

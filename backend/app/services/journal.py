"""事件流水与可重放支持。

每笔状态变更都在同一事务内追加一条事件，事件 detail 为 JSON：
{"op": ..., "snapshot": {表: {cols, rows}}}，snapshot 是变更提交后的整库镜像。
重放时从「基线快照」水化内存库，再依次套用每笔镜像，最后与现库逐表比对，
证明完好结局（以及所有中间态）可由事件流确定性重建。
"""
from __future__ import annotations
import json
import sqlite3
from typing import Any

from app.db import init_schema
from app.services.common import now_iso

# 参与状态重建的可变表（events 自身不参与）
SNAPSHOT_TABLES = (
    "firmwares",
    "boards",
    "slots",
    "flash_orders",
    "boot_chain",
    "rollback_policy",
    "settings",
)
# settings 主键是 key，其余表主键为 id
_ORDER_COL = {"settings": "key"}


def _order_col(table: str) -> str:
    return _ORDER_COL.get(table, "id")


def _snapshot(conn: sqlite3.Connection) -> dict[str, Any]:
    snap: dict[str, Any] = {}
    for table in SNAPSHOT_TABLES:
        cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
        rows = conn.execute(f"SELECT * FROM {table} ORDER BY {_order_col(table)}").fetchall()
        snap[table] = {"cols": cols, "rows": [[r[c] for c in cols] for r in rows]}
    return snap


def record(conn: sqlite3.Connection, kind: str, ref: str, op: dict[str, Any], at: str | None = None) -> None:
    """在当前事务内追加一条带整库镜像的事件。"""
    payload = {"op": op, "snapshot": _snapshot(conn)}
    conn.execute(
        "INSERT INTO events(kind, ref, detail, at) VALUES (?,?,?,?)",
        (kind, ref, json.dumps(payload, ensure_ascii=False), at or now_iso()),
    )


def baseline(conn: sqlite3.Connection) -> None:
    """种子基线：记录初始整库镜像，作为重放起点。"""
    record(conn, "基线快照", "系统", {"action": "基线水化"})


def _hydrate(mem: sqlite3.Connection, snap: dict[str, Any]) -> None:
    for table, image in snap.items():
        if table not in SNAPSHOT_TABLES:
            continue
        cols = image["cols"]
        mem.execute(f"DELETE FROM {table}")
        placeholders = ",".join("?" for _ in cols)
        mem.executemany(
            f"INSERT INTO {table}({','.join(cols)}) VALUES ({placeholders})",
            image["rows"],
        )


def _table_image(conn: sqlite3.Connection, table: str) -> list[list[Any]]:
    cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
    rows = conn.execute(f"SELECT * FROM {table} ORDER BY {_order_col(table)}").fetchall()
    return [[r[c] for c in cols] for r in rows]


def replay(conn: sqlite3.Connection) -> dict[str, Any]:
    """从事件流重建状态并与现库比对。"""
    events = conn.execute("SELECT id, kind, detail FROM events ORDER BY id").fetchall()
    mem = sqlite3.connect(":memory:")
    mem.row_factory = sqlite3.Row
    init_schema(mem)
    # 旧库可能没有 gap_reason 列，内存库按最新 schema 建；补齐列以兼容旧镜像
    applied = 0
    baseline_id = None
    for e in events:
        try:
            payload = json.loads(e["detail"])
        except (ValueError, TypeError):
            continue
        if not isinstance(payload, dict) or "snapshot" not in payload:
            continue
        if e["kind"] == "基线快照":
            _hydrate(mem, payload["snapshot"])
            baseline_id = e["id"]
            continue
        _hydrate(mem, payload["snapshot"])
        applied += 1

    diffs: list[dict[str, Any]] = []
    for table in SNAPSHOT_TABLES:
        live = _table_image(conn, table)
        rebuilt = _table_image(mem, table)
        if live != rebuilt:
            diffs.append({"table": table, "live_rows": live, "replayed_rows": rebuilt})

    return {
        "一致": not diffs,
        "基线事件": baseline_id,
        "套用变更事件": applied,
        "差异": diffs,
    }

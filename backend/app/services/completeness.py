"""写闪完好联合裁决 —— 臂一：绑绿才能完好。

所有写闪/启动色/切槽的状态迁移只在这里发生，路由层只做参数解包。
每个写函数自管一笔 `BEGIN IMMEDIATE` 事务，并在提交前写带镜像的事件，
保证：联合原子、四面同源、结局可重放。
"""
from __future__ import annotations
import functools
import sqlite3
import time

from fastapi import HTTPException

from app.db import connect
from app.services import journal
from app.services.common import now_iso

# 槽写态 / 单据状态（两套词汇，勿混用）
WRITING = "写闪中"
PENDING = "待完好"
INTACT = "完好"          # 槽 write_state
ORDER_DONE = "已完成"    # flash_orders.status：当前代表槽完好态
ORDER_ARCHIVED = "已归档"  # flash_orders.status：被同槽新写闪顶替的历史成单，留档可核
EMPTY = "空"

# 启动色
GREEN = "绿"
YELLOW = "黄"
RED = "红"
GRAY = "灰"

# 缺口原因（红灯完好账，可核）
GAP_NOT_TRIED = "未试启动"
GAP_RED = "启动色红"
GAP_TURNED_RED = "运行中转红"

VALID_COLORS = {GREEN, YELLOW, RED}


def _immediate(conn: sqlite3.Connection) -> None:
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")


def _get_chain(conn: sqlite3.Connection, board_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM boot_chain WHERE board_id=?", (board_id,)).fetchone()


def _project_slot_colors(conn: sqlite3.Connection, board_id: int, chain_color: str) -> None:
    """板链色投影：已写槽跟板色，空槽恒灰。"""
    conn.execute(
        """
        UPDATE slots
        SET boot_color = CASE WHEN write_state=? THEN ? ELSE ? END
        WHERE board_id=?
        """,
        (EMPTY, GRAY, chain_color, board_id),
    )


def _conflict(msg: str) -> HTTPException:
    return HTTPException(status_code=409, detail=msg)


def _retry_busy(fn):
    """WAL 单写者：撞锁是瞬时资源争用，整笔事务退避重试而非判裁决失败。

    每次重试都由被装饰函数自行新建连接，上一轮未提交的改动随其连接关闭而
    回滚，故不会留下半笔或重复单。仅吞 SQLITE_BUSY/LOCKED；HTTPException
    （404/409/400 等真实裁决）与其它异常照常上抛、绝不重试。
    """
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        last: sqlite3.OperationalError | None = None
        for attempt in range(60):
            try:
                return fn(*args, **kwargs)
            except sqlite3.OperationalError as exc:
                msg = str(exc)
                if "locked" not in msg and "busy" not in msg:
                    raise
                last = exc
                time.sleep(min(0.02 * (attempt + 1), 0.3))
        raise last  # type: ignore[misc]
    return wrapper


# ---------------------------------------------------------------- 开写闪
@_retry_busy
def create_flash(board_id: int, target_slot: str, firmware_id: int) -> dict:
    conn = connect()
    try:
        _immediate(conn)
        board = conn.execute("SELECT * FROM boards WHERE id=?", (board_id,)).fetchone()
        fw = conn.execute("SELECT * FROM firmwares WHERE id=?", (firmware_id,)).fetchone()
        slot = conn.execute(
            "SELECT * FROM slots WHERE board_id=? AND slot_key=?",
            (board_id, target_slot),
        ).fetchone()
        if not board or not fw or not slot:
            conn.rollback()
            raise HTTPException(400, "板卡/固件/槽位不存在")

        busy = conn.execute(
            "SELECT id FROM flash_orders WHERE board_id=? AND target_slot=? AND status IN (?,?)",
            (board_id, target_slot, WRITING, PENDING),
        ).fetchone()
        if busy:
            conn.rollback()
            raise _conflict(
                f"板卡 {board['name']} 槽 {target_slot} 已有在途写闪单 #{busy['id']}，须先收口或重开"
            )
        # 同槽历史成单先归档：槽即将被新写覆盖，旧成单不再代表当前完好态（I1 单槽一致）
        conn.execute(
            "UPDATE flash_orders SET status=?, note=? WHERE board_id=? AND target_slot=? AND status=?",
            (ORDER_ARCHIVED, "同槽重新写闪，历史成单归档", board_id, target_slot, ORDER_DONE),
        )

        ts = now_iso()
        cur = conn.execute(
            """
            INSERT INTO flash_orders(board_id, target_slot, firmware_id, status, gap_reason, note, created_at)
            VALUES (?,?,?,?,?,?,?)
            """,
            (board_id, target_slot, firmware_id, WRITING, None, "联合裁决开写", ts),
        )
        oid = cur.lastrowid
        # 开写：槽落写闪中、清角色为空闲；投影随后按板链色统一刷新（写闪中属已写，跟链色）
        conn.execute(
            "UPDATE slots SET write_state=?, firmware_id=?, role=? WHERE id=?",
            (WRITING, firmware_id, "空闲", slot["id"]),
        )
        chain = _get_chain(conn, board_id)
        _project_slot_colors(conn, board_id, chain["color"] if chain else GRAY)
        journal.record(
            conn, "写闪", f"order-{oid}",
            {"action": "开写闪", "board_id": board_id, "target_slot": target_slot,
             "firmware_id": firmware_id},
            at=ts,
        )
        conn.commit()
        return dict(conn.execute("SELECT * FROM flash_orders WHERE id=?", (oid,)).fetchone())
    finally:
        conn.close()


# ---------------------------------------------------------------- 收口（联合裁决）
@_retry_busy
def close_flash(oid: int) -> dict:
    conn = connect()
    try:
        _immediate(conn)
        order = conn.execute("SELECT * FROM flash_orders WHERE id=?", (oid,)).fetchone()
        if not order:
            conn.rollback()
            raise HTTPException(404, "写闪单不存在")
        # 已完成幂等
        if order["status"] == ORDER_DONE:
            conn.rollback()
            return {"ok": True, "blocked": False, "order": dict(order)}

        board_id = order["board_id"]
        target = order["target_slot"]
        chain = _get_chain(conn, board_id)
        slot = conn.execute(
            "SELECT * FROM slots WHERE board_id=? AND slot_key=?",
            (board_id, target),
        ).fetchone()

        chain_color = chain["color"] if chain else GRAY
        tried = (slot["role"] == "现运行") or (chain and chain["pending_slot"] == target)

        block_reason: str | None = None
        if chain_color == RED:
            block_reason = GAP_RED
        elif chain_color != GREEN:
            block_reason = GAP_NOT_TRIED  # 黄/灰：尚未跑绿
        elif not tried:
            block_reason = GAP_NOT_TRIED  # 链绿但该槽没被切去试启动

        ts = now_iso()
        if block_reason is not None:
            # 联合不成立：写闪状态机不许越过，单与槽同落待完好并挂可核缺口
            conn.execute(
                "UPDATE flash_orders SET status=?, gap_reason=?, note=? WHERE id=?",
                (PENDING, block_reason, f"联合裁决拦截：{block_reason}", oid),
            )
            conn.execute(
                "UPDATE slots SET write_state=? WHERE board_id=? AND slot_key=?",
                (PENDING, board_id, target),
            )
            # 槽从「写闪中」转为已写，boot_color 须立即跟板链色（空槽仍灰）
            _project_slot_colors(conn, board_id, chain_color)
            journal.record(
                conn, "写闪拦截", f"order-{oid}",
                {"action": "收口拦截", "order_id": oid, "board_id": board_id,
                 "target_slot": target, "chain_color": chain_color, "gap_reason": block_reason},
                at=ts,
            )
            conn.commit()
            out = dict(conn.execute("SELECT * FROM flash_orders WHERE id=?", (oid,)).fetchone())
            return {"ok": False, "blocked": True, "gap_reason": block_reason, "order": out}

        # 联合成立：写闪完好与启动色绿在同一事务落定
        conn.execute(
            "UPDATE flash_orders SET status=?, gap_reason=NULL, note=? WHERE id=?",
            (ORDER_DONE, "绑绿联合收口为完好", oid),
        )
        conn.execute(
            "UPDATE slots SET write_state=?, boot_color=? WHERE board_id=? AND slot_key=?",
            (INTACT, GREEN, board_id, target),
        )
        journal.record(
            conn, "写闪收口", f"order-{oid}",
            {"action": "绑绿收口", "order_id": oid, "board_id": board_id,
             "target_slot": target, "chain_color": GREEN},
            at=ts,
        )
        conn.commit()
        out = dict(conn.execute("SELECT * FROM flash_orders WHERE id=?", (oid,)).fetchone())
        return {"ok": True, "blocked": False, "order": out}
    finally:
        conn.close()


# ---------------------------------------------------------------- 探针色（红灯不可压完好）
@_retry_busy
def set_boot_color(board_id: int, color: str, fail_streak: int) -> dict:
    if color not in VALID_COLORS:
        raise HTTPException(400, f"非法启动色 {color}，仅支持 {sorted(VALID_COLORS)}")
    conn = connect()
    try:
        _immediate(conn)
        chain = _get_chain(conn, board_id)
        if not chain:
            conn.rollback()
            raise HTTPException(404, "启动链不存在")
        ts = now_iso()
        conn.execute(
            "UPDATE boot_chain SET color=?, fail_streak=?, updated_at=? WHERE board_id=?",
            (color, fail_streak, ts, board_id),
        )
        _project_slot_colors(conn, board_id, color)

        reopened: list[int] = []
        if color == RED:
            # 红灯不可压完好：降级所有完好槽、重开对应成单为待完好挂红账
            demoted = conn.execute(
                "SELECT id, slot_key FROM slots WHERE board_id=? AND write_state=?",
                (board_id, INTACT),
            ).fetchall()
            for s in demoted:
                conn.execute(
                    "UPDATE slots SET write_state=? WHERE id=?",
                    (PENDING, s["id"]),
                )
                order = conn.execute(
                    "SELECT id FROM flash_orders WHERE board_id=? AND target_slot=? AND status=?",
                    (board_id, s["slot_key"], ORDER_DONE),
                ).fetchone()
                if order:
                    conn.execute(
                        "UPDATE flash_orders SET status=?, gap_reason=?, note=? WHERE id=?",
                        (PENDING, GAP_TURNED_RED, "运行中探针转红，降级挂账", order["id"]),
                    )
                    reopened.append(order["id"])
            # 本就待完好的在途单（非本次降级）：红成为主导阻塞，刷新为启动色红
            if reopened:
                placeholders = ",".join("?" for _ in reopened)
                conn.execute(
                    f"UPDATE flash_orders SET gap_reason=? WHERE board_id=? AND status=? "
                    f"AND id NOT IN ({placeholders})",
                    (GAP_RED, board_id, PENDING, *reopened),
                )
            else:
                conn.execute(
                    "UPDATE flash_orders SET gap_reason=? WHERE board_id=? AND status=?",
                    (GAP_RED, board_id, PENDING),
                )

        journal.record(
            conn, "启动色", f"board-{board_id}",
            {"action": "探针色", "board_id": board_id, "color": color,
             "fail_streak": fail_streak, "降级重开单": reopened},
            at=ts,
        )
        conn.commit()
        out = dict(conn.execute("SELECT * FROM boot_chain WHERE board_id=?", (board_id,)).fetchone())
        out["降级重开单"] = reopened
        return out
    finally:
        conn.close()


# ---------------------------------------------------------------- 切槽（Arm1 闸）
@_retry_busy
def switch_slot(board_id: int, target_slot: str) -> dict:
    conn = connect()
    try:
        _immediate(conn)
        board = conn.execute("SELECT * FROM boards WHERE id=?", (board_id,)).fetchone()
        slot = conn.execute(
            "SELECT * FROM slots WHERE board_id=? AND slot_key=?",
            (board_id, target_slot),
        ).fetchone()
        if not board or not slot:
            conn.rollback()
            raise HTTPException(400, "板卡或槽位不存在")
        if slot["write_state"] in (EMPTY, WRITING):
            conn.rollback()
            raise _conflict(f"目标槽 {target_slot} 写态={slot['write_state']}，未写固件，禁止切槽")

        chain = _get_chain(conn, board_id)
        chain_color = chain["color"] if chain else GRAY
        if slot["write_state"] == PENDING and chain_color == RED:
            conn.rollback()
            raise _conflict(f"目标槽 {target_slot} 挂启动色红账（待完好），红灯未清禁止切槽")

        ts = now_iso()
        conn.execute(
            "UPDATE slots SET role=? WHERE board_id=? AND slot_key!=?",
            ("空闲", board_id, target_slot),
        )
        conn.execute(
            "UPDATE slots SET role=?, boot_color=? WHERE board_id=? AND slot_key=?",
            ("现运行", GREEN, board_id, target_slot),
        )
        conn.execute("UPDATE boards SET active_slot=? WHERE id=?", (target_slot, board_id))
        conn.execute(
            "UPDATE boot_chain SET pending_slot=NULL, color=?, fail_streak=0, updated_at=? WHERE board_id=?",
            (GREEN, ts, board_id),
        )
        # 切槽归绿后，同板其余已写槽投影也跟绿（空槽仍灰）
        _project_slot_colors(conn, board_id, GREEN)
        journal.record(
            conn, "切槽", f"board-{board_id}",
            {"action": "切槽", "board_id": board_id, "target_slot": target_slot},
            at=ts,
        )
        conn.commit()
        return {"board_id": board_id, "active_slot": target_slot, "color": GREEN}
    finally:
        conn.close()


# ---------------------------------------------------------------- 只读：缺口计数 + 不变量
def gap_summary(conn: sqlite3.Connection) -> dict:
    rows = conn.execute(
        """
        SELECT gap_reason, COUNT(*) AS c
        FROM flash_orders
        WHERE status=? AND gap_reason IS NOT NULL
        GROUP BY gap_reason
        """,
        (PENDING,),
    ).fetchall()
    by_reason = {r["gap_reason"]: r["c"] for r in rows}
    total = sum(by_reason.values())
    return {"待完好缺口总数": total, "按原因": by_reason}


def check_invariants(conn: sqlite3.Connection) -> list[dict]:
    violations: list[dict] = []

    # I0 绑绿：完好槽 ⇒ 板链绿且槽投影绿
    i0 = conn.execute(
        """
        SELECT s.id, s.board_id, s.slot_key, s.boot_color, c.color AS chain_color
        FROM slots s JOIN boot_chain c ON c.board_id=s.board_id
        WHERE s.write_state=? AND (c.color!=? OR s.boot_color!=?)
        """,
        (INTACT, GREEN, GREEN),
    ).fetchall()
    for r in i0:
        violations.append({"code": "I0-红灯压完好", "slot_id": r["id"],
                           "board_id": r["board_id"], "slot": r["slot_key"],
                           "chain_color": r["chain_color"], "slot_color": r["boot_color"]})

    # I1 单槽一致：成单 ⇒ 槽完好
    i1 = conn.execute(
        """
        SELECT o.id, o.board_id, o.target_slot, s.write_state
        FROM flash_orders o JOIN slots s
          ON s.board_id=o.board_id AND s.slot_key=o.target_slot
        WHERE o.status=? AND s.write_state!=?
        """,
        (ORDER_DONE, INTACT),
    ).fetchall()
    for r in i1:
        violations.append({"code": "I1-单槽不一致", "order_id": r["id"],
                           "board_id": r["board_id"], "slot": r["target_slot"],
                           "slot_write_state": r["write_state"]})

    # I2 成单无账
    i2 = conn.execute(
        "SELECT id, gap_reason FROM flash_orders WHERE status=? AND gap_reason IS NOT NULL",
        (ORDER_DONE,),
    ).fetchall()
    for r in i2:
        violations.append({"code": "I2-成单挂红账", "order_id": r["id"], "gap_reason": r["gap_reason"]})

    # I3 投影一致：已写槽跟板色，空槽恒灰
    i3 = conn.execute(
        """
        SELECT s.id, s.board_id, s.slot_key, s.write_state, s.boot_color, c.color AS chain_color
        FROM slots s JOIN boot_chain c ON c.board_id=s.board_id
        WHERE (s.write_state=? AND s.boot_color!=?)
           OR (s.write_state!=? AND s.boot_color!=c.color)
        """,
        (EMPTY, GRAY, EMPTY),
    ).fetchall()
    for r in i3:
        violations.append({"code": "I3-投影不一致", "slot_id": r["id"],
                           "board_id": r["board_id"], "slot": r["slot_key"],
                           "write_state": r["write_state"],
                           "slot_color": r["boot_color"], "chain_color": r["chain_color"]})

    # I4 单在途：同一板卡同一槽当前至多一张未结（写闪中/待完好）单
    i4 = conn.execute(
        """
        SELECT board_id, target_slot, COUNT(*) AS c
        FROM flash_orders
        WHERE status IN (?,?)
        GROUP BY board_id, target_slot HAVING c>1
        """,
        (WRITING, PENDING),
    ).fetchall()
    for r in i4:
        violations.append({"code": "I4-同槽多单在途", "board_id": r["board_id"],
                           "slot": r["target_slot"], "count": r["c"]})

    return violations

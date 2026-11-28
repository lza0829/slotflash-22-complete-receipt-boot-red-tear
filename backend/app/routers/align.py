from __future__ import annotations
from fastapi import APIRouter
from app.db import db
from app.services import completeness, journal
from app.services import boot_paint
from app.services import boot_paint_panel
from app.services import boot_paint_ledger

router = APIRouter(tags=["校验屏"])


def _surface_align_impl():
    with db() as conn:
        slots = conn.execute(
            """
            SELECT s.id, s.board_id, b.name AS board_name, s.slot_key, s.role, s.write_state,
                   s.boot_color, b.active_slot
            FROM slots s JOIN boards b ON b.id=s.board_id
            ORDER BY s.board_id, s.slot_key
            """
        ).fetchall()
        boots = conn.execute(
            "SELECT board_id, color, fail_streak, pending_slot FROM boot_chain"
        ).fetchall()
        orders = conn.execute(
            """
            SELECT id, board_id, target_slot, status, gap_reason
            FROM flash_orders ORDER BY id DESC LIMIT 20
            """
        ).fetchall()
        policy = conn.execute("SELECT mode, hold_sec FROM rollback_policy WHERE id=1").fetchone()
        gaps = completeness.gap_summary(conn)
        violations = completeness.check_invariants(conn)
        return {
            "闪槽投影": [dict(r) for r in slots],
            "启动链投影": [dict(r) for r in boots],
            "写闪近单": [dict(r) for r in orders],
            "回退拨": dict(policy) if policy else {},
            "完好缺口计数": gaps,
            "不变量自检": {"通过": not violations, "违背项": violations},
        }


@router.post("/校验/重放")
def replay_snapshot():
    # 从事件流重建整库并逐表比对，证明完好结局可重放
    with db() as conn:
        return journal.replay(conn)

@router.get("/校验")
def align_snapshot():
    out = _surface_align_impl()
    with db() as _sc:
        return boot_paint_panel.panel_align_overlay(boot_paint.overlay_overview(out, _sc), _sc)


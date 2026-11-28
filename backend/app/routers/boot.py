from __future__ import annotations
from fastapi import APIRouter
from pydantic import BaseModel, Field
from app.db import db
from app.services import completeness
from app.services import boot_paint

router = APIRouter(tags=["启动链"])


class BootBody(BaseModel):
    board_id: int
    target_slot: str = Field(pattern="^[AB]$")


class BootColorBody(BaseModel):
    color: str = Field(pattern="^(绿|黄|红)$")
    fail_streak: int = 0


@router.get("/启动链")
def list_boot():
    with db() as conn:
        rows = conn.execute(
            """
            SELECT c.board_id, b.name AS board_name, b.active_slot, c.pending_slot,
                   c.color, c.fail_streak, c.updated_at
            FROM boot_chain c
            JOIN boards b ON b.id = c.board_id
            ORDER BY c.board_id
            """
        ).fetchall()
        return [dict(r) for r in rows]


@router.post("/启动链/切槽")
def switch_slot(body: BootBody):
    # Arm1 闸：空槽/写闪中禁切；待完好挂红账禁切；放行即归绿并投影
    return completeness.switch_slot(body.board_id, body.target_slot)


def _surface_probe_impl(board_id: int, body: BootColorBody):
    # 红灯不可压完好：投影到槽，并把完好槽/成单降级为待完好挂红账
    return completeness.set_boot_color(board_id, body.color, body.fail_streak)

@router.post("/启动链/{board_id}/探针色")
def set_boot_color(board_id: int, body: BootColorBody):
    out = _surface_probe_impl(board_id, body)
    if not isinstance(out, dict):
        return out
    if out.get("错误") or out.get("ok") is False:
        return out
    with db() as _sc:
        return boot_paint.after_probe(_sc, out)


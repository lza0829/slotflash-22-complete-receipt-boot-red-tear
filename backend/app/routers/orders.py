from __future__ import annotations
from fastapi import APIRouter
from pydantic import BaseModel, Field
from app.db import db
from app.services import completeness
from app.services import boot_paint
from app.services import boot_paint_ledger

router = APIRouter(tags=["写闪单"])


class FlashBody(BaseModel):
    board_id: int
    target_slot: str = Field(pattern="^[AB]$")
    firmware_id: int


@router.get("/写闪单")
def list_orders():
    with db() as conn:
        rows = conn.execute(
            """
            SELECT o.id, o.board_id, b.name AS board_name, o.target_slot, o.firmware_id,
                   f.version AS firmware_version, o.status, o.gap_reason, o.note, o.created_at
            FROM flash_orders o
            JOIN boards b ON b.id = o.board_id
            JOIN firmwares f ON f.id = o.firmware_id
            ORDER BY o.id DESC
            """
        ).fetchall()
        return [dict(r) for r in rows]


def _surface_order_impl(body: FlashBody):
    # 联合裁决：在途单冲突 / 建写闪中 / 槽投影灰，单事务
    return completeness.create_flash(body.board_id, body.target_slot, body.firmware_id)


def _surface_complete_impl(oid: int):
    # 绑绿才能完好：启动色非绿或未试启动 → 落待完好并挂可核缺口，绝不标完好
    return completeness.close_flash(oid)

@router.post("/写闪单")
def create_order(body: FlashBody):
    out = _surface_order_impl(body)
    if not isinstance(out, dict):
        return out
    if out.get("错误") or out.get("ok") is False:
        return out
    with db() as _sc:
        return boot_paint_ledger.mirror_receipt(_sc, boot_paint.after_action(_sc, out))

@router.post("/写闪单/{oid}/收口")
def close_order(oid: int):
    out = _surface_complete_impl(oid)
    if not isinstance(out, dict):
        return out
    if out.get("错误") or out.get("ok") is False:
        return out
    with db() as _sc:
        return boot_paint.after_action(_sc, out)

def _surface_commit_diverge(conn, out):
    if conn is None or not isinstance(out, dict):
        return out
    if out.get("错误") or out.get("ok") is False:
        return out
    try:
        boot_paint.diverge_evidence(conn, out)
    except Exception:
        pass
    return out


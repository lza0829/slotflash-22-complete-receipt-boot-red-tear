from __future__ import annotations
from fastapi import APIRouter
from pydantic import BaseModel, Field
from app.db import db
from app.services import completeness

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


@router.post("/写闪单")
def create_order(body: FlashBody):
    # 联合裁决（单事务 BEGIN IMMEDIATE）：在途冲突 / 建写闪中 / 槽投影，原样返回真实库态
    return completeness.create_flash(body.board_id, body.target_slot, body.firmware_id)


@router.post("/写闪单/{oid}/收口")
def close_order(oid: int):
    # 绑绿才能完好：启动色非绿或未试启动 → 落待完好并挂可核缺口，绝不标完好、不刷假回执
    return completeness.close_flash(oid)

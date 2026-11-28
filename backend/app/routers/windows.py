from __future__ import annotations
from fastapi import APIRouter
from app.db import tx
from app.services import gate
from app.services.common import rows_to_list

router = APIRouter(tags=["复位窗"])


@router.get("/复位窗")
def list_windows(board_id: int | None = None):
    with tx() as conn:
        gate.settle_all(conn)
        if board_id is None:
            rows = conn.execute("SELECT * FROM reset_windows ORDER BY id DESC LIMIT 80").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM reset_windows WHERE board_id=? ORDER BY id DESC LIMIT 80",
                (board_id,),
            ).fetchall()
        return rows_to_list(rows)

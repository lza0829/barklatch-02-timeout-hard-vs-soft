from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from app.db import db, tx
from app.services import gate
from app.services.common import emit, now_iso, row_to_dict, rows_to_list

router = APIRouter(tags=["业务写口"])


class WriteIn(BaseModel):
    board_id: int
    payload: str = Field(min_length=1, max_length=200)


@router.get("/写口")
def list_writes(board_id: int | None = None):
    with db() as conn:
        if board_id is None:
            rows = conn.execute("SELECT * FROM write_attempts ORDER BY id DESC LIMIT 80").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM write_attempts WHERE board_id=? ORDER BY id DESC LIMIT 80",
                (board_id,),
            ).fetchall()
        return rows_to_list(rows)


@router.post("/写口/试写")
def try_write(body: WriteIn):
    reject: str | None = None
    receipt: dict | None = None
    with tx() as conn:
        b = conn.execute("SELECT * FROM boards WHERE id=?", (body.board_id,)).fetchone()
        if not b:
            raise HTTPException(404, "板不存在")
        # 先与超时闸同一事务收口：到点该扳的已扳、该挂的已挂，再按同一投影判写。
        gate.settle_board(conn, body.board_id)
        b = conn.execute("SELECT * FROM boards WHERE id=?", (body.board_id,)).fetchone()
        proj = gate.project_board(conn, b)
        now = now_iso()

        if not proj["write_allowed"]:
            if proj["gate_state"] == gate.GATE_WINDOW_LOCK:
                note = "复位窗内禁业务写"
            elif proj["gate_state"] == gate.GATE_LATCHED:
                note = "已扳闩，禁止业务写"
            elif proj["gate_state"] == gate.GATE_PENDING_TRIP:
                note = "超时待扳，禁止业务写"
            else:
                note = f"{proj['gate_state']}，禁止业务写"
            cur = conn.execute(
                "INSERT INTO write_attempts(board_id, payload, result, at, note) VALUES (?,?,?,?,?)",
                (body.board_id, body.payload, "拒写", now, note),
            )
            emit(conn, "拒写", f"板#{body.board_id} {note}", str(cur.lastrowid))
            receipt = row_to_dict(
                conn.execute("SELECT * FROM write_attempts WHERE id=?", (cur.lastrowid,)).fetchone()
            )
            receipt["board_view"] = proj
            # 回执必须在拒写后仍然落库：先提交，出了事务再抛 409。
            reject = note
        else:
            note = "开闩放行" if proj["gate_state"] == gate.GATE_OPEN else f"{proj['gate_state']}，按开闩放行"
            cur = conn.execute(
                "INSERT INTO write_attempts(board_id, payload, result, at, note) VALUES (?,?,?,?,?)",
                (body.board_id, body.payload, "写成", now, note),
            )
            emit(conn, "业务写", f"板#{body.board_id} 写成（{proj['gate_state']}）", str(cur.lastrowid))
            receipt = row_to_dict(
                conn.execute("SELECT * FROM write_attempts WHERE id=?", (cur.lastrowid,)).fetchone()
            )
            receipt["board_view"] = proj

    if reject is not None:
        raise HTTPException(409, {"收到": "拒写", "原因": reject, "回执": receipt})
    return receipt

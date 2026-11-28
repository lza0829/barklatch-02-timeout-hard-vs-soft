from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from app.db import db, tx
from app.services import gate
from app.services.common import emit, now_iso, row_to_dict, rows_to_list

router = APIRouter(tags=["板卡册"])


class BoardIn(BaseModel):
    name: str = Field(min_length=1)
    timeout_sec: int = Field(default=8, ge=1, le=120)
    note: str = ""


class TimeoutIn(BaseModel):
    timeout_sec: int = Field(ge=1, le=120)
    reason: str = "人工改超时"


@router.get("/板卡")
def list_boards():
    with tx() as conn:
        # 读前先按当前臂结算：板卡册不得显示「已到点却仍开闩」的旧口径。
        gate.settle_all(conn)
        boards = conn.execute("SELECT * FROM boards ORDER BY id").fetchall()
        return [gate.project_board(conn, b) for b in boards]


@router.post("/板卡")
def create_board(body: BoardIn):
    with db() as conn:
        cur = conn.execute(
            "INSERT INTO boards(name, timeout_sec, latch_state, feed_generation, last_feed_at, note) VALUES (?,?,?,?,?,?)",
            (body.name, body.timeout_sec, "开闩", 1, now_iso(), body.note),
        )
        bid = cur.lastrowid
        emit(conn, "板卡登记", f"板#{bid} {body.name}", str(bid))
        return row_to_dict(conn.execute("SELECT * FROM boards WHERE id=?", (bid,)).fetchone())


@router.post("/板卡/{board_id}/超时")
def set_timeout(board_id: int, body: TimeoutIn):
    """改超时阈值与超时收口同一事务：新阈值一旦使板到点，立即按当前臂收口。

    并发「改超时 + 扳闩」由 BEGIN IMMEDIATE 串行化，绝不走出两套结局。
    """
    with tx() as conn:
        b = conn.execute("SELECT * FROM boards WHERE id=?", (board_id,)).fetchone()
        if not b:
            raise HTTPException(404, "板不存在")
        conn.execute(
            "INSERT INTO board_timeout_history(board_id, timeout_sec, at, reason) VALUES (?,?,?,?)",
            (board_id, body.timeout_sec, now_iso(), body.reason),
        )
        conn.execute("UPDATE boards SET timeout_sec=? WHERE id=?", (body.timeout_sec, board_id))
        settled = gate.settle_board(conn, board_id)
        board = conn.execute("SELECT * FROM boards WHERE id=?", (board_id,)).fetchone()
        return {"board": gate.project_board(conn, board), "settled": settled}


@router.post("/板卡/{board_id}/撤册")
def retire_board(board_id: int):
    with tx() as conn:
        b = conn.execute("SELECT * FROM boards WHERE id=?", (board_id,)).fetchone()
        if not b:
            raise HTTPException(404, "板不存在")
        gate.settle_board(conn, board_id)
        open_miss = conn.execute(
            "SELECT COUNT(*) AS c FROM miss_ledgers WHERE board_id=? AND status='待补'",
            (board_id,),
        ).fetchone()["c"]
        open_win = conn.execute(
            "SELECT COUNT(*) AS c FROM reset_windows WHERE board_id=? AND status='开窗'",
            (board_id,),
        ).fetchone()["c"]
        if open_miss or open_win:
            raise HTTPException(409, "有未收口漏喂或复位窗，拒撤")
        conn.execute("DELETE FROM boards WHERE id=?", (board_id,))
        emit(conn, "板卡撤册", f"板#{board_id} 已撤", str(board_id))
        return {"ok": True, "id": board_id}

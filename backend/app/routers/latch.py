from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.db import db, tx
from app.services import gate
from app.services.common import row_to_dict, rows_to_list

router = APIRouter(tags=["复位闩"])


class TripIn(BaseModel):
    board_id: int
    reason: str = "超时未喂"


@router.get("/闩事件")
def list_latch_events(board_id: int | None = None):
    with db() as conn:
        if board_id is None:
            rows = conn.execute("SELECT * FROM latch_events ORDER BY id DESC LIMIT 80").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM latch_events WHERE board_id=? ORDER BY id DESC LIMIT 80",
                (board_id,),
            ).fetchall()
        return rows_to_list(rows)


@router.post("/闩/扳闩")
def trip_latch(body: TripIn):
    with tx() as conn:
        b = conn.execute("SELECT * FROM boards WHERE id=?", (body.board_id,)).fetchone()
        if not b:
            raise HTTPException(404, "板不存在")
        try:
            res = gate.manual_trip(conn, body.board_id, body.reason)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        board = conn.execute("SELECT * FROM boards WHERE id=?", (body.board_id,)).fetchone()
        return {
            "action": res["action"],
            "miss_ledger_id": res["miss_ledger_id"],
            "window_id": res["window_id"],
            "board": gate.project_board(conn, board),
        }


@router.post("/闩/恢复")
def recover_latch(body: TripIn):
    with tx() as conn:
        b = conn.execute("SELECT * FROM boards WHERE id=?", (body.board_id,)).fetchone()
        if not b:
            raise HTTPException(404, "板不存在")
        try:
            res = gate.recover(conn, body.board_id, body.reason)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        board = conn.execute("SELECT * FROM boards WHERE id=?", (body.board_id,)).fetchone()
        return {**res, "board": gate.project_board(conn, board)}


@router.get("/闩/闸记录")
def list_gate_runs(board_id: int | None = None):
    with db() as conn:
        if board_id is None:
            rows = conn.execute("SELECT * FROM gate_runs ORDER BY id DESC LIMIT 80").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM gate_runs WHERE board_id=? ORDER BY id DESC LIMIT 80",
                (board_id,),
            ).fetchall()
        return rows_to_list(rows)


@router.get("/闩/闸记录/{run_id}/重放")
def replay(run_id: int):
    with db() as conn:
        try:
            return gate.replay_run(conn, run_id)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc


@router.get("/闩/对照")
def compare(board_id: int):
    with db() as conn:
        try:
            return gate.compare_arms(conn, board_id)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc

from __future__ import annotations
from fastapi import APIRouter, HTTPException
from app.db import tx
from app.services import gate
from app.services.common import row_to_dict, rows_to_list

router = APIRouter(tags=["对读屏"])


def _board_bundle(conn, now):
    """五路同一口径：板卡册投影、开窗、待补、闸记录都出自 gate.project_board。"""
    boards = conn.execute("SELECT * FROM boards ORDER BY id").fetchall()
    projections = [gate.project_board(conn, b, now) for b in boards]
    return projections


@router.get("/对读")
def align_snapshot():
    with tx() as conn:
        # 对读屏先按当前臂结算，否则读侧可能仍显示「到点却开闩」的旧画面。
        gate.settle_all(conn)
        projections = _board_bundle(conn, None)
        open_windows = rows_to_list(
            conn.execute("SELECT * FROM reset_windows WHERE status='开窗' ORDER BY id").fetchall()
        )
        open_miss = rows_to_list(
            conn.execute("SELECT * FROM miss_ledgers WHERE status='待补' ORDER BY id").fetchall()
        )
        recent_feeds = rows_to_list(
            conn.execute("SELECT * FROM feed_ticks ORDER BY id DESC LIMIT 12").fetchall()
        )
        recent_writes = rows_to_list(
            conn.execute("SELECT * FROM write_attempts ORDER BY id DESC LIMIT 12").fetchall()
        )
        recent_gate = rows_to_list(
            conn.execute("SELECT * FROM gate_runs ORDER BY id DESC LIMIT 12").fetchall()
        )
        arm = gate.get_arm(conn)
        # 自证一致性：板卡册口径与实际开窗/缺口投影是否对得上。
        warnings = []
        for p in projections:
            if p["latch_state"] == "已扳闩" and p["open_window_id"] is None:
                warnings.append(f"板#{p['board_id']} 已扳闩却无开窗")
            if p["latch_state"] == "开闩" and p["open_window_id"] is not None:
                warnings.append(f"板#{p['board_id']} 开闩却残留开窗#{p['open_window_id']}")
            if p["gate_state"] == gate.GATE_PENDING_TRIP:
                warnings.append(f"板#{p['board_id']} 到点未收口")
        return {
            "全局臂": arm,
            "板卡投影": projections,
            "开窗投影": open_windows,
            "待补漏喂": open_miss,
            "近节拍": recent_feeds,
            "近写口": recent_writes,
            "近闸记录": recent_gate,
            "口径告警": warnings,
        }


@router.get("/对读/板/{board_id}")
def align_board(board_id: int):
    with tx() as conn:
        gate.settle_board(conn, board_id)
        board = conn.execute("SELECT * FROM boards WHERE id=?", (board_id,)).fetchone()
        if not board:
            raise HTTPException(404, "板不存在")
        win = row_to_dict(
            conn.execute(
                "SELECT * FROM reset_windows WHERE board_id=? ORDER BY id DESC LIMIT 1",
                (board_id,),
            ).fetchone()
        )
        miss = row_to_dict(
            conn.execute(
                "SELECT * FROM miss_ledgers WHERE board_id=? ORDER BY id DESC LIMIT 1",
                (board_id,),
            ).fetchone()
        )
        last_feed = row_to_dict(
            conn.execute(
                "SELECT * FROM feed_ticks WHERE board_id=? ORDER BY id DESC LIMIT 1",
                (board_id,),
            ).fetchone()
        )
        last_run = row_to_dict(
            conn.execute(
                "SELECT * FROM gate_runs WHERE board_id=? ORDER BY id DESC LIMIT 1",
                (board_id,),
            ).fetchone()
        )
        return {
            "板": gate.project_board(conn, board),
            "最近复位窗": win,
            "最近漏喂": miss,
            "最近节拍": last_feed,
            "最近闸记录": last_run,
        }

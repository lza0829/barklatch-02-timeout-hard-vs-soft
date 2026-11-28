from __future__ import annotations
from app.db import db, init_schema
from app.services.common import emit, now_iso


def seed_if_empty() -> None:
    with db() as conn:
        init_schema(conn)
        # 已有库也补默认臂，避免老库里缺 timeout_arm 时口径漂移。
        conn.execute(
            "INSERT OR IGNORE INTO settings(key, value) VALUES ('timeout_arm', '硬扳')"
        )
        n = conn.execute("SELECT COUNT(*) AS c FROM boards").fetchone()["c"]
        if n:
            return
        now = now_iso()
        boards = [
            ("北廊传感板-A", 8, "开闩", 1, now, "主传感"),
            ("北廊传感板-B", 10, "开闩", 1, now, "备传感"),
            ("南仓执行板-1", 6, "开闩", 1, now, "执行环"),
        ]
        for name, timeout, latch, gen, last, note in boards:
            conn.execute(
                "INSERT INTO boards(name, timeout_sec, latch_state, feed_generation, last_feed_at, note) VALUES (?,?,?,?,?,?)",
                (name, timeout, latch, gen, last, note),
            )
        for bid in (1, 2, 3):
            conn.execute(
                "INSERT INTO feed_ticks(board_id, generation, at, source) VALUES (?,?,?,?)",
                (bid, 1, now, "种子"),
            )
        conn.execute(
            "INSERT INTO settings(key, value) VALUES (?, ?), (?, ?), (?, ?)",
            ("default_timeout_sec", "8", "reset_window_sec", "20", "miss_auto_open", "1"),
        )
        emit(conn, "种子", "三块板已登记，节拍世代=1，闩态=开闩")

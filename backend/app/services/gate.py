"""超时闸：全局只贯彻一种口径。

本模块是「到点是否算开闩、写口是否放行、漏喂是否必须挂账」的唯一权威。
所有五路投影（板卡册 / 漏喂台账 / 业务写口 / 对读屏 / 复位窗）都必须经由
`project_board` 取口径，不得各自读 latch_state 另立一套。

两臂（全局同一时刻只生效一种）：
  硬扳（ARM_HARD，默认）：到点整笔扳闩并开复位窗；写口不得再写成；超时缺口
                          记「待补」而非开闩成功；读侧不得仍显示安全开闩。
  挂缺（ARM_SOFT）：到点先挂漏喂缺口、保持开闩；暂不扳，但缺口必须可核；
                    对读/流水不得装成仍安全开闩；挂缺关闭前写口仍可按开闩试。

超时抵达与扳闩收口必须同一事务：`settle_board` 在调用方的 `tx()` 内完成全部
写入；任何一步抛错，调用方事务整体回滚到扳前快照。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.services.common import emit, now_iso

ARM_HARD = "硬扳"
ARM_SOFT = "挂缺"
ARMS = (ARM_HARD, ARM_SOFT)

_ARM_ALIASES = {
    ARM_HARD: ARM_HARD,
    ARM_SOFT: ARM_SOFT,
    "hard": ARM_HARD,
    "hard_trip": ARM_HARD,
    "硬扳闩": ARM_HARD,
    "soft": ARM_SOFT,
    "soft_miss": ARM_SOFT,
    "挂缺臂": ARM_SOFT,
}

# 投影里的口径标签
GATE_LATCHED = "已扳闩"
GATE_SOFT_GAP = "开闩·挂缺"
GATE_SOFT_CLOSED = "开闩·超时未恢(缺口已核销)"
GATE_OPEN = "开闩"
GATE_STALE_GAP = "开闩·遗留缺口"
GATE_PENDING_TRIP = "超时待扳"
GATE_WINDOW_LOCK = "开窗禁写"


def parse_iso(value) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _now(now: datetime | None = None) -> datetime:
    return (now or datetime.now(timezone.utc)).replace(microsecond=0)


def _setting(conn, key: str, default: str) -> str:
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def get_arm(conn) -> str:
    raw = (_setting(conn, "timeout_arm", ARM_HARD) or "").strip()
    return _ARM_ALIASES.get(raw, ARM_HARD)


def normalize_arm(value: str) -> str:
    arm = _ARM_ALIASES.get((value or "").strip(), None)
    if arm is None:
        raise ValueError(f"未知超时臂：{value}（只认 {ARM_HARD}/{ARM_SOFT}）")
    return arm


def board_due_at(board) -> datetime | None:
    last = parse_iso(board["last_feed_at"])
    if last is None:
        return None
    return last + timedelta(seconds=int(board["timeout_sec"]))


def is_overdue(board, now: datetime) -> bool:
    due = board_due_at(board)
    return due is not None and _now(now) >= due


def _open_gap(conn, board_id: int):
    return conn.execute(
        "SELECT * FROM miss_ledgers WHERE board_id=? AND status='待补' ORDER BY id DESC LIMIT 1",
        (board_id,),
    ).fetchone()


def _open_window(conn, board_id: int):
    return conn.execute(
        "SELECT * FROM reset_windows WHERE board_id=? AND status='开窗' ORDER BY id DESC LIMIT 1",
        (board_id,),
    ).fetchone()


def _ensure_gap(conn, board_id: int, at: datetime, detail: str) -> tuple[int, bool]:
    row = _open_gap(conn, board_id)
    if row:
        return int(row["id"]), False
    cur = conn.execute(
        "INSERT INTO miss_ledgers(board_id, status, opened_at, detail) VALUES (?,?,?,?)",
        (board_id, "待补", at.isoformat(), detail),
    )
    return int(cur.lastrowid), True


def _ensure_window(conn, board_id: int, at: datetime, win_sec: int) -> tuple[int, bool]:
    row = _open_window(conn, board_id)
    if row:
        # 半截脏窗：已有开窗但没有有效扳闩时也复用同一扇，绝不叠加第二扇。
        if not row["forbid_write"]:
            conn.execute("UPDATE reset_windows SET forbid_write=1 WHERE id=?", (row["id"],))
        return int(row["id"]), False
    closes = (at + timedelta(seconds=win_sec)).isoformat()
    cur = conn.execute(
        "INSERT INTO reset_windows(board_id, status, opened_at, closes_at, forbid_write) VALUES (?,?,?,?,1)",
        (board_id, "开窗", at.isoformat(), closes),
    )
    return int(cur.lastrowid), True


def _record_run(
    conn,
    *,
    board_id: int,
    at: datetime,
    due: datetime | None,
    timeout_sec: int,
    arm: str,
    overdue: bool,
    outcome: str,
    latch_before: str,
    latch_after: str,
    counts_as_open: bool,
    write_allowed: bool,
    miss_id: int | None,
    window_id: int | None,
    detail: str,
) -> int:
    cur = conn.execute(
        """
        INSERT INTO gate_runs(
          board_id, evaluated_at, due_at, timeout_sec, arm, overdue, outcome,
          latch_before, latch_after, counts_as_open, write_allowed,
          miss_ledger_id, window_id, detail
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            board_id,
            at.isoformat(),
            due.isoformat() if due else None,
            timeout_sec,
            arm,
            1 if overdue else 0,
            outcome,
            latch_before,
            latch_after,
            1 if counts_as_open else 0,
            1 if write_allowed else 0,
            miss_id,
            window_id,
            detail,
        ),
    )
    emit(conn, "超时闸", f"板#{board_id} {arm}·{outcome}：{detail}", str(cur.lastrowid))
    return int(cur.lastrowid)


def _mark_settled(conn, board_id: int, due: datetime, arm: str) -> None:
    conn.execute(
        "UPDATE boards SET settled_due_at=?, settled_arm=? WHERE id=?",
        (due.isoformat(), arm, board_id),
    )


def _set_latch(conn, board_id: int, state: str) -> None:
    conn.execute("UPDATE boards SET latch_state=? WHERE id=?", (state, board_id))


def _reconcile_dirty_windows(conn, board, at: datetime) -> list[int]:
    """板闩是开闩时，任何开窗都是半截脏窗：就地关掉并留痕，绝不假装没看见。

    只处理「闩开 + 窗开」这一种脏法；硬扳流程里先扳闩再开窗，不会误伤。
    """
    if board["latch_state"] == "已扳闩":
        return []
    rows = conn.execute(
        "SELECT * FROM reset_windows WHERE board_id=? AND status='开窗'",
        (board["id"],),
    ).fetchall()
    closed = []
    for w in rows:
        conn.execute(
            "UPDATE reset_windows SET status='脏窗关窗', closes_at=? WHERE id=?",
            (at.isoformat(), w["id"]),
        )
        emit(
            conn,
            "脏窗收口",
            f"板#{board['id']} 开闩却残留开窗#{w['id']}，就地关窗",
            str(w["id"]),
        )
        closed.append(int(w["id"]))
    return closed


def project_board(conn, board, now: datetime | None = None) -> dict:
    """五路共用口径。纯读，不写库。"""
    at = _now(now)
    arm = get_arm(conn)
    due = board_due_at(board)
    overdue = due is not None and at >= due
    latched = board["latch_state"] == "已扳闩"
    gap = _open_gap(conn, board["id"])
    win = _open_window(conn, board["id"])
    win_locks = bool(win and win["forbid_write"])

    counts_as_open: bool
    write_allowed: bool
    if latched:
        gate_state = GATE_LATCHED
        counts_as_open = False
        write_allowed = False
    elif win_locks:
        # 半截脏窗：闩还开着但窗口禁写，仍算「开窗禁写」，不得装成安全开闩。
        gate_state = GATE_WINDOW_LOCK
        counts_as_open = True
        write_allowed = False
    elif arm == ARM_SOFT and gap:
        # 挂缺臂：闩仍开、写口仍可按开闩试，但对读必须亮明「挂缺」。
        gate_state = GATE_SOFT_GAP
        counts_as_open = True
        write_allowed = True
    elif arm == ARM_SOFT and overdue:
        # 缺口虽已核销，但时钟仍过点、且本回合未再喂：不得装成安全开闩。
        # 写口仍可按开闩试（挂缺臂语义），但对读必须亮明「超时未恢」。
        gate_state = GATE_SOFT_CLOSED
        counts_as_open = True
        write_allowed = True
    elif overdue and arm == ARM_HARD:
        # 正常应由 settle 收口；此处兜底，读侧也绝不显示安全开闩。
        gate_state = GATE_PENDING_TRIP
        counts_as_open = False
        write_allowed = False
    elif gap:
        gate_state = GATE_STALE_GAP
        counts_as_open = True
        write_allowed = True
    else:
        gate_state = GATE_OPEN
        counts_as_open = True
        write_allowed = True

    view = dict(board)  # 保留 id/name/timeout_sec/feed_generation 等原字段给前端
    view.update(
        {
            "board_id": board["id"],
            "due_at": due.isoformat() if due else None,
            "overdue": overdue,
            "arm": arm,
            "gate_state": gate_state,
            "counts_as_open": counts_as_open,
            "write_allowed": write_allowed,
            "open_miss_id": int(gap["id"]) if gap else None,
            "open_window_id": int(win["id"]) if win else None,
            "settled_due_at": board["settled_due_at"] if "settled_due_at" in board.keys() else None,
            "settled_arm": board["settled_arm"] if "settled_arm" in board.keys() else None,
            "evaluated_at": at.isoformat(),
        }
    )
    return view


def _trip_locked(conn, board, at: datetime, *, reason: str, trigger: str, arm: str, due, fault=None) -> dict:
    """在写事务内整笔扳闩：改闩态→开窗→挂缺→留痕，缺一即整笔回滚。

    fault 仅供压测注入，在闩态改完、窗未开时抛错，验证「扳前快照」回滚。
    """
    win_sec = int(_setting(conn, "reset_window_sec", "20"))
    gap_id, gap_new = _ensure_gap(conn, board["id"], at, f"超时扳闩缺口：{reason}")
    _set_latch(conn, board["id"], "已扳闩")
    if fault is not None:
        fault("after_latch_before_window")
    window_id, win_new = _ensure_window(conn, board["id"], at, win_sec)
    cur = conn.execute(
        "INSERT INTO latch_events(board_id, action, generation, at, detail) VALUES (?,?,?,?,?)",
        (board["id"], "扳闩", board["feed_generation"], at.isoformat(), reason),
    )
    run_id = _record_run(
        conn,
        board_id=board["id"],
        at=at,
        due=due,
        timeout_sec=int(board["timeout_sec"]),
        arm=arm,
        overdue=True,
        outcome="tripped" if trigger == "超时" else "manual_tripped",
        latch_before="开闩",
        latch_after="已扳闩",
        counts_as_open=False,
        write_allowed=False,
        miss_id=gap_id,
        window_id=window_id,
        detail=f"{trigger}扳闩：{reason}；开窗{win_sec}s；缺口#{gap_id} 待补",
    )
    if due is not None:
        _mark_settled(conn, board["id"], due, arm)
    return {
        "run_id": run_id,
        "latch_event_id": int(cur.lastrowid),
        "miss_ledger_id": gap_id,
        "miss_created": gap_new,
        "window_id": window_id,
        "window_created": win_new,
        "action": "tripped",
    }


def _soft_settle(conn, board, at: datetime, *, due: datetime, arm: str) -> dict:
    """挂缺臂：只挂可核缺口，保持开闩；绝不偷偷开窗或改闩态。"""
    existing = _open_gap(conn, board["id"])
    gap_id, gap_new = _ensure_gap(conn, board["id"], at, f"超时挂缺（{ARM_SOFT}）：到点未恢，暂不扳，缺口待补")
    if gap_new:
        outcome = "missed_open"
        detail = f"到点未恢，挂缺#{gap_id} 待补，闩仍开，写口可按开闩试"
    else:
        outcome = "missed_again"
        detail = f"到点未恢，沿用挂缺#{gap_id}，闩仍开"
    run_id = _record_run(
        conn,
        board_id=board["id"],
        at=at,
        due=due,
        timeout_sec=int(board["timeout_sec"]),
        arm=arm,
        overdue=True,
        outcome=outcome,
        latch_before="开闩",
        latch_after="开闩",
        counts_as_open=True,
        write_allowed=True,
        miss_id=gap_id,
        window_id=None,
        detail=detail,
    )
    _mark_settled(conn, board["id"], due, arm)
    return {
        "run_id": run_id,
        "miss_ledger_id": gap_id,
        "miss_created": gap_new,
        "window_id": None,
        "window_created": False,
        "action": "missed" if existing is None else "missed_again",
    }


def settle_board(conn, board_id: int, now: datetime | None = None, fault=None) -> dict | None:
    """幂等结算一块板的超时闸。必须在写事务（tx）内调用。

    返回本次实际发生的动作；未到点或本回合已用同臂收口则返回 None。
    """
    at = _now(now)
    board = conn.execute("SELECT * FROM boards WHERE id=?", (board_id,)).fetchone()
    if not board:
        raise KeyError(f"板#{board_id} 不存在")
    arm = get_arm(conn)
    due = board_due_at(board)
    if due is None:
        return None

    # 板闩开着却残留开窗，先就地收脏窗（半截脏窗不进矩阵也得能消掉）。
    if board["latch_state"] != "已扳闩":
        _reconcile_dirty_windows(conn, board, at)

    if at < due:
        return None

    due_s = due.isoformat()
    seeded = board["settled_due_at"] == due_s and board["settled_arm"] == arm

    if board["latch_state"] == "已扳闩":
        if seeded:
            return None
        # 已在闩上（人工或先前扳闩），但本回合还没按当前臂收口：补齐缺窗/缺账。
        gap_id, gap_new = _ensure_gap(conn, board["id"], at, "超时未恢，扳闩在案，缺口补挂待补")
        window_id, win_new = _ensure_window(conn, board["id"], at, int(_setting(conn, "reset_window_sec", "20")))
        run_id = _record_run(
            conn,
            board_id=board["id"],
            at=at,
            due=due,
            timeout_sec=int(board["timeout_sec"]),
            arm=arm,
            overdue=True,
            outcome="already_tripped",
            latch_before="已扳闩",
            latch_after="已扳闩",
            counts_as_open=False,
            write_allowed=False,
            miss_id=gap_id,
            window_id=window_id,
            detail="已扳闩，补收口至同一事务口径",
        )
        _mark_settled(conn, board["id"], due, arm)
        return {
            "run_id": run_id,
            "miss_ledger_id": gap_id,
            "miss_created": gap_new,
            "window_id": window_id,
            "window_created": win_new,
            "action": "already_tripped",
        }

    if seeded:
        return None

    if arm == ARM_HARD:
        return _trip_locked(conn, board, at, reason="超时未喂", trigger="超时", arm=arm, due=due, fault=fault)
    return _soft_settle(conn, board, at, due=due, arm=arm)


def settle_all(conn, now: datetime | None = None) -> list[dict]:
    """结算全部板。五路读投影与写口都先调它，保证只看一版口径。"""
    at = _now(now)
    ids = [r["id"] for r in conn.execute("SELECT id FROM boards ORDER BY id").fetchall()]
    out = []
    for bid in ids:
        res = settle_board(conn, bid, at)
        if res:
            out.append({"board_id": bid, **res})
    return out


def manual_trip(conn, board_id: int, reason: str, now: datetime | None = None) -> dict:
    """人工扳闩：与超时扳闩走同一收口例程，绝不叠出第二扇窗/第二条缺口。"""
    at = _now(now)
    board = conn.execute("SELECT * FROM boards WHERE id=?", (board_id,)).fetchone()
    if not board:
        raise KeyError(f"板#{board_id} 不存在")
    if board["latch_state"] == "已扳闩":
        raise ValueError("已经扳闩")
    arm = get_arm(conn)
    due = board_due_at(board)
    return _trip_locked(
        conn, board, at, reason=reason, trigger="人工", arm=arm, due=due if due and at >= due else None
    )


def recover(conn, board_id: int, reason: str, now: datetime | None = None) -> dict:
    """恢复开闩：关掉残留开窗、世代+1。挂缺台账不自动关闭，保留可核。"""
    at = _now(now)
    board = conn.execute("SELECT * FROM boards WHERE id=?", (board_id,)).fetchone()
    if not board:
        raise KeyError(f"板#{board_id} 不存在")
    if board["latch_state"] != "已扳闩":
        raise ValueError("当前未扳闩")
    new_gen = int(board["feed_generation"]) + 1
    closed = conn.execute(
        "UPDATE reset_windows SET status='关窗', closes_at=? WHERE board_id=? AND status='开窗'",
        (at.isoformat(), board_id),
    ).rowcount
    conn.execute(
        "UPDATE boards SET latch_state='开闩', feed_generation=?, last_feed_at=? WHERE id=?",
        (new_gen, at.isoformat(), board_id),
    )
    conn.execute(
        "INSERT INTO latch_events(board_id, action, generation, at, detail) VALUES (?,?,?,?,?)",
        (board_id, "恢复", new_gen, at.isoformat(), reason or "人工恢复"),
    )
    emit(conn, "恢复", f"板#{board_id} 世代→{new_gen}，关窗{closed}扇", str(board_id))
    return {
        "board_id": board_id,
        "generation": new_gen,
        "windows_closed": int(closed),
        "latch_state": "开闩",
    }


def replay_run(conn, run_id: int) -> dict:
    """按留痕重算「超时后还算不算开闩」，校验与当时判定一致（可重放）。"""
    run = conn.execute("SELECT * FROM gate_runs WHERE id=?", (run_id,)).fetchone()
    if not run:
        raise KeyError(f"闸记录#{run_id} 不存在")
    at = parse_iso(run["evaluated_at"])
    due = parse_iso(run["due_at"])
    recomputed_overdue = bool(due is not None and at is not None and at >= due)
    recomputed_open = run["latch_after"] == "开闩"
    recomputed_write = run["latch_after"] == "开闩"
    return {
        "run_id": int(run["id"]),
        "板": int(run["board_id"]),
        "臂": run["arm"],
        "结局": run["outcome"],
        "当时判定": {
            "overdue": bool(run["overdue"]),
            "counts_as_open": bool(run["counts_as_open"]),
            "write_allowed": bool(run["write_allowed"]),
            "latch_after": run["latch_after"],
        },
        "重算": {
            "overdue": recomputed_overdue,
            "counts_as_open": recomputed_open,
            "write_allowed": recomputed_write,
        },
        "一致": (
            bool(run["overdue"]) == recomputed_overdue
            and bool(run["counts_as_open"]) == recomputed_open
            and bool(run["write_allowed"]) == recomputed_write
        ),
        "输入": {
            "evaluated_at": run["evaluated_at"],
            "due_at": run["due_at"],
            "timeout_sec": run["timeout_sec"],
            "latch_before": run["latch_before"],
        },
    }


def compare_arms(conn, board_id: int, now: datetime | None = None) -> dict:
    """对照两臂在同一「到点未恢」夹具下的结局（纯推演，不改库）。"""
    at = _now(now)
    board = conn.execute("SELECT * FROM boards WHERE id=?", (board_id,)).fetchone()
    if not board:
        raise KeyError(f"板#{board_id} 不存在")
    due = board_due_at(board)
    overdue = due is not None and at >= due
    latched = board["latch_state"] == "已扳闩"
    gap = _open_gap(conn, board_id)
    win = _open_window(conn, board_id)

    def arm_view(arm: str) -> dict:
        if latched:
            return {
                "arm": arm,
                "would_trip": False,
                "would_open_gap": False,
                "latch_after": "已扳闩",
                "counts_as_open": False,
                "write_allowed": False,
                "verdict": "已扳闩，写口必失败，须先恢复",
            }
        if arm == ARM_HARD:
            return {
                "arm": arm,
                "would_trip": overdue,
                "would_open_gap": overdue and not gap,
                "latch_after": "已扳闩" if overdue else "开闩",
                "counts_as_open": not overdue,
                "write_allowed": not overdue,
                "verdict": (
                    "点写口必失败：到点整笔扳闩、开窗禁写、缺口记待补，读侧不显示开闩"
                    if overdue
                    else "未到点，写口放行"
                ),
            }
        return {
            "arm": arm,
            "would_trip": False,
            "would_open_gap": overdue and not gap,
            "latch_after": "开闩",
            "counts_as_open": True,
            "write_allowed": not (win and win["forbid_write"]),
            "verdict": (
                "点写口仍可按开闩试成：暂不扳，但缺口必须可核，对读亮明挂缺"
                if overdue
                else "未到点，写口放行"
            ),
        }

    return {
        "board_id": board_id,
        "evaluated_at": at.isoformat(),
        "due_at": due.isoformat() if due else None,
        "overdue": overdue,
        "当前全局臂": get_arm(conn),
        "硬扳": arm_view(ARM_HARD),
        "挂缺": arm_view(ARM_SOFT),
        "结论相反": arm_view(ARM_HARD)["write_allowed"] != arm_view(ARM_SOFT)["write_allowed"],
    }

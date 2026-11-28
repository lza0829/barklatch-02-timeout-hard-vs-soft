"""超时闸压力矩阵：两臂在同一「到点未恢」夹具下结论必须相反，且五路同口径。

覆盖题面要求的压测路径：
  1. 超时硬扳
  2. 超时挂漏喂仍开闩
  3. 改超时与扳闩并发
  4. 半截开窗回滚
  5. 到点瞬间点写口
  6. 硬扳后再喂是否必须先恢复
  7. 挂缺关闭后是否允许不经恢复继续写
"""

from __future__ import annotations

import importlib
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)


@pytest.fixture()
def app_client(tmp_path, monkeypatch):
    monkeypatch.setenv("BARKLATCH_DB", str(tmp_path / "gate.db"))
    # 重新导入，让 config.DB_PATH 指向临时库。
    for mod in [m for m in list(sys.modules) if m == "app" or m.startswith("app.")]:
        sys.modules.pop(mod, None)
    main = importlib.import_module("app.main")
    with TestClient(main.app) as client:
        yield client, main


def set_arm(client, arm):
    r = client.post("/api/板规", json={"key": "timeout_arm", "value": arm})
    assert r.status_code == 200, r.text
    return r.json()


def make_overdue(client, board_id, *, timeout=None):
    """把板的最后喂狗时刻推远，使其「到点未恢」。"""
    from app.db import db  # 延迟导入，已指向临时库

    with db() as conn:
        row = conn.execute("SELECT timeout_sec FROM boards WHERE id=?", (board_id,)).fetchone()
        to = timeout or row["timeout_sec"]
        long_ago = (
            datetime.now(timezone.utc) - timedelta(seconds=to + 5)
        ).replace(microsecond=0).isoformat()
        conn.execute(
            "UPDATE boards SET last_feed_at=?, settled_due_at=NULL, settled_arm=NULL WHERE id=?",
            (long_ago, board_id),
        )


def board_proj(client, board_id):
    boards = client.get("/api/板卡").json()
    return next(b for b in boards if b["board_id"] == board_id)


def db_ctx():
    from app.db import tx

    return tx()


def settle_now(client, board_id):
    """显式触发一次结算并返回该板投影。"""
    return board_proj(client, board_id)


def write(client, board_id, payload="cfg=1"):
    return client.post("/api/写口/试写", json={"board_id": board_id, "payload": payload})


# ---- 1. 硬扳臂：到点整笔扳闩 ----
def test_hard_arm_trips_on_due(app_client):
    client, _ = app_client
    set_arm(client, "硬扳")
    make_overdue(client, 1)
    proj = board_proj(client, 1)
    assert proj["latch_state"] == "已扳闩"
    assert proj["gate_state"] == "已扳闩"
    assert proj["counts_as_open"] is False
    assert proj["open_window_id"] is not None
    assert proj["open_miss_id"] is not None


# ---- 2. 挂缺臂：到点仍开闩，但挂缺可核 ----
def test_soft_arm_keeps_open_but_flags_gap(app_client):
    client, _ = app_client
    set_arm(client, "挂缺")
    make_overdue(client, 1)
    proj = board_proj(client, 1)
    assert proj["latch_state"] == "开闩"
    assert proj["gate_state"] == "开闩·挂缺"
    assert proj["counts_as_open"] is True
    assert proj["write_allowed"] is True
    assert proj["open_miss_id"] is not None
    assert proj["open_window_id"] is None  # 挂缺不得偷开窗


# ---- 同一夹具两臂结论相反 ----
def test_same_fixture_opposite_write_outcomes(app_client):
    client, _ = app_client

    set_arm(client, "硬扳")
    make_overdue(client, 1)
    hard = write(client, 1)
    assert hard.status_code == 409
    assert hard.json()["detail"]["收到"] == "拒写"

    set_arm(client, "挂缺")
    make_overdue(client, 2)
    soft = write(client, 2)
    assert soft.status_code == 200
    assert soft.json()["result"] == "写成"


# ---- 3. 五路同口径 ----
def test_five_projections_agree_hard(app_client):
    client, _ = app_client
    set_arm(client, "硬扳")
    make_overdue(client, 1)

    boards = client.get("/api/板卡").json()
    align = client.get("/api/对读").json()
    windows = client.get("/api/复位窗").json()
    miss = client.get("/api/漏喂").json()
    latch_events = client.get("/api/闩事件").json()

    proj = next(b for b in boards if b["board_id"] == 1)
    a_proj = next(b for b in align["板卡投影"] if b["board_id"] == 1)
    assert proj["gate_state"] == a_proj["gate_state"] == "已扳闩"
    assert any(w["board_id"] == 1 and w["status"] == "开窗" for w in windows)
    assert any(m["board_id"] == 1 and m["status"] == "待补" for m in miss)
    assert any(e["board_id"] == 1 and e["action"] == "扳闩" for e in latch_events)
    assert align["口径告警"] == []


# ---- 4. 到点瞬间点写口：硬扳必失败，挂缺仍可试成 ----
def test_write_at_due_instant(app_client):
    client, _ = app_client
    set_arm(client, "硬扳")
    make_overdue(client, 1)
    r = write(client, 1)
    assert r.status_code == 409

    set_arm(client, "挂缺")
    make_overdue(client, 2)
    r2 = write(client, 2)
    assert r2.status_code == 200


# ---- 5. 拒写回执必须落库（不被事务回滚吃掉）----
def test_reject_receipt_is_persisted(app_client):
    client, _ = app_client
    set_arm(client, "硬扳")
    make_overdue(client, 1)
    r = write(client, 1)
    assert r.status_code == 409
    rows = client.get("/api/写口?board_id=1").json()
    assert any(row["result"] == "拒写" for row in rows)


# ---- 6. 硬扳后再喂必须先恢复 ----
def test_hard_arm_feed_requires_recover(app_client):
    client, _ = app_client
    set_arm(client, "硬扳")
    make_overdue(client, 1)
    r = client.post("/api/节拍/喂狗", json={"board_id": 1, "source": "人工"})
    assert r.status_code == 409
    assert "恢复" in r.json()["detail"]
    rec = client.post("/api/闩/恢复", json={"board_id": 1, "reason": "修好"})
    assert rec.status_code == 200
    ok = client.post("/api/节拍/喂狗", json={"board_id": 1, "source": "人工"})
    assert ok.status_code == 200


# ---- 7. 挂缺关闭后不经恢复继续写 ----
def test_soft_gap_closed_then_write_without_recover(app_client):
    client, _ = app_client
    set_arm(client, "挂缺")
    make_overdue(client, 1)
    proj = board_proj(client, 1)
    gid = proj["open_miss_id"]
    assert gid is not None
    r = client.post("/api/漏喂/关闭", json={"ledger_id": gid, "note": "已补"})
    assert r.status_code == 200
    w = write(client, 1)
    assert w.status_code == 200
    proj = board_proj(client, 1)
    assert proj["latch_state"] == "开闩"
    # 时钟仍过点、本回合未再喂：不得装成安全开闩，必须亮明「超时未恢」。
    assert proj["gate_state"] == "开闩·超时未恢(缺口已核销)"
    assert proj["counts_as_open"] is True
    assert proj["write_allowed"] is True


# ---- 硬扳臂下缺口在闩上时不得核销 ----
def test_hard_arm_cannot_close_gap_while_latched(app_client):
    client, _ = app_client
    set_arm(client, "硬扳")
    make_overdue(client, 1)
    gid = board_proj(client, 1)["open_miss_id"]
    r = client.post("/api/漏喂/关闭", json={"ledger_id": gid, "note": "想赖账"})
    assert r.status_code == 409
    client.post("/api/闩/恢复", json={"board_id": 1, "reason": "修好"})
    r2 = client.post("/api/漏喂/关闭", json={"ledger_id": gid, "note": "已补"})
    assert r2.status_code == 200


# ---- 8. 改超时与扳闩并发：同一事务串行，不得两套结局 ----
def test_concurrent_settimeout_and_trip(app_client):
    import threading

    client, _ = app_client
    set_arm(client, "硬扳")
    # 板 2 未到点，board 3 也未到点。
    results = {}

    def do_trip():
        results["trip"] = client.post("/api/闩/扳闩", json={"board_id": 3, "reason": "并发"}).status_code

    def do_timeout():
        results["timeout"] = client.post(
            "/api/板卡/3/超时", json={"timeout_sec": 1, "reason": "并发改小"}
        ).status_code

    t1 = threading.Thread(target=do_trip)
    t2 = threading.Thread(target=do_timeout)
    t1.start(); t2.start(); t1.join(); t2.join()

    # 两种串行顺序都合法：若改超时先落地并已把板扳上，人工扳闩会被 409 拒；
    # 若人工扳闩先落地，改超时再结算就是幂等补齐。两种结局下 invariant 相同。
    assert results["timeout"] == 200
    assert results["trip"] in (200, 409)
    # 无论谁先，最终只有一扇开窗、一条待补缺口，且闩只扳一次。
    wins = [w for w in client.get("/api/复位窗?board_id=3").json() if w["status"] == "开窗"]
    gaps = [m for m in client.get("/api/漏喂?board_id=3").json() if m["status"] == "待补"]
    assert len(wins) == 1
    assert len(gaps) == 1
    latches = [e for e in client.get("/api/闩事件?board_id=3").json() if e["action"] == "扳闩"]
    assert len(latches) == 1
    assert board_proj(client, 3)["latch_state"] == "已扳闩"


# ---- 9. 半截开窗回滚：扳闩事务中途失败退回扳前快照 ----
def test_half_open_window_rollback(app_client, monkeypatch):
    client, main = app_client
    from app.db import db
    from app.services import gate

    set_arm(client, "硬扳")
    make_overdue(client, 1)

    def boom(stage):
        raise RuntimeError(f"注入故障@{stage}")

    # 到点后 settle 在闩态改完、窗未开时炸；整笔回滚到扳前快照。
    with pytest.raises(RuntimeError):
        with db_ctx() as conn:
            gate.settle_board(conn, 1, fault=boom)

    # 用原始库读回滚后的快照，绝不经投影（投影会再次结算并真的扳闩）。
    with db() as conn:
        b = conn.execute("SELECT * FROM boards WHERE id=1").fetchone()
        wins = conn.execute("SELECT * FROM reset_windows WHERE board_id=1").fetchall()
        gaps = conn.execute("SELECT * FROM miss_ledgers WHERE board_id=1").fetchall()
    assert b["latch_state"] == "开闩"
    assert wins == []
    assert gaps == []


# ---- 10. 半截脏窗：闩开却残留开窗，被就地收口 ----
def test_dirty_window_reclaimed(app_client):
    client, main = app_client
    from app.db import db

    set_arm(client, "硬扳")
    with db() as conn:
        conn.execute(
            "INSERT INTO reset_windows(board_id, status, opened_at, closes_at, forbid_write) VALUES (?,?,?,?,1)",
            (1, "开窗", datetime.now(timezone.utc).replace(microsecond=0).isoformat(), None),
        )
    # 板 1 并未到点（种子刚喂过），但闩开 + 窗开 = 脏窗，读时应被关掉。
    proj = board_proj(client, 1)
    assert proj["open_window_id"] is None
    wins = [w for w in client.get("/api/复位窗?board_id=1").json() if w["status"] == "开窗"]
    assert wins == []


# ---- 11. 可重放：按留痕重算「超时后还算不算开闩」 ----
def test_replay_is_deterministic(app_client):
    client, _ = app_client
    for arm in ("硬扳", "挂缺"):
        set_arm(client, arm)
        make_overdue(client, 1)
        board_proj(client, 1)  # 触发结算写闸记录
        runs = client.get("/api/闩/闸记录?board_id=1").json()
        assert runs, f"{arm} 应产生闸记录"
        rep = client.get(f"/api/闩/闸记录/{runs[0]['id']}/重放").json()
        assert rep["一致"] is True
        if arm == "硬扳":
            assert rep["当时判定"]["counts_as_open"] is False
        # 硬扳后闩在上，须先恢复；挂缺闩仍开。统一恢复+重新喂再造下一轮夹具。
        client.post("/api/闩/恢复", json={"board_id": 1, "reason": "重放夹具"})
        client.post("/api/节拍/喂狗", json={"board_id": 1, "source": "重放夹具"})
        # 挂缺臂遗留的待补缺口会挡住恢复后的开闩语义，这里核销，避免跨轮串味。
        for m in client.get("/api/漏喂?board_id=1").json():
            if m["status"] == "待补":
                client.post("/api/漏喂/关闭", json={"ledger_id": m["id"], "note": "夹具核销"})


# ---- 12. 两臂对照端点：同夹具结论相反 ----
def test_compare_arms_endpoint(app_client):
    client, _ = app_client
    set_arm(client, "硬扳")
    make_overdue(client, 1)
    cmp = client.get("/api/闩/对照?board_id=1").json()
    assert cmp["overdue"] is True
    assert cmp["结论相反"] is True
    assert cmp["硬扳"]["write_allowed"] is False
    assert cmp["挂缺"]["write_allowed"] is True


# ---- 13. 全局只贯彻一种臂 ----
def test_single_global_arm(app_client):
    client, _ = app_client
    set_arm(client, "挂缺")
    cmp = client.get("/api/闩/对照?board_id=1").json()
    assert cmp["当前全局臂"] == "挂缺"
    bad = client.post("/api/板规", json={"key": "timeout_arm", "value": "第三臂"})
    assert bad.status_code == 400
    assert client.get("/api/板规/臂").json()["arm"] == "挂缺"


# ---- 14. 幂等：同一回合重复读/写不重复扳闩 ----
def test_idempotent_settle(app_client):
    client, _ = app_client
    set_arm(client, "硬扳")
    make_overdue(client, 1)
    board_proj(client, 1)
    board_proj(client, 1)
    runs = client.get("/api/闩/闸记录?board_id=1").json()
    assert len(runs) == 1
    latches = [e for e in client.get("/api/闩事件?board_id=1").json() if e["action"] == "扳闩"]
    assert len(latches) == 1


# ---- 15. 改超时触发到点：同一事务内收口 ----
def test_settimeout_triggers_settlement(app_client):
    client, _ = app_client
    set_arm(client, "硬扳")
    # 先喂一记并让时钟偏移已知：把最后喂狗设成 T，超时改成 1s 必然到点。
    make_overdue(client, 2, timeout=1)  # 只推 last_feed_at，尚未经投影结算
    r = client.post("/api/板卡/2/超时", json={"timeout_sec": 1, "reason": "改小"})
    assert r.status_code == 200
    body = r.json()
    assert body["settled"] is not None  # 新阈值使板到点，事务内即收口
    assert body["board"]["latch_state"] == "已扳闩"
    assert body["board"]["gate_state"] == "已扳闩"


# ---- 16. 开窗禁写投影：闩开但窗锁 → 写口禁写、不装安全 ----
def test_window_lock_projection(app_client):
    client, _ = app_client
    from app.db import db
    from datetime import datetime, timezone

    # 未到点，但人为插入一扇开窗（半截脏窗的另一面：窗在、闩开）。
    # 读投影对闩开+窗开会先收脏窗，因此这里改为：闩已扳但窗未关时写口必禁写。
    set_arm(client, "硬扳")
    make_overdue(client, 1)
    proj = board_proj(client, 1)  # 已扳 + 开窗
    assert proj["latch_state"] == "已扳闩"
    assert proj["write_allowed"] is False
    w = write(client, 1)
    assert w.status_code == 409


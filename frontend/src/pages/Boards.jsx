import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Boards() {
  const [rows, setRows] = useState([]);
  const [name, setName] = useState("新板");
  const [timeoutSec, setTimeoutSec] = useState(8);
  const [editId, setEditId] = useState("");
  const [editTimeout, setEditTimeout] = useState(8);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");

  const load = async () => {
    setErr("");
    try {
      setRows(await api.boards());
    } catch (e) {
      setErr(String(e.message || e));
    }
  };

  useEffect(() => {
    load();
  }, []);

  const create = async () => {
    setErr("");
    setMsg("");
    try {
      await api.createBoard({ name, timeout_sec: Number(timeoutSec), note: "" });
      setMsg("已登记");
      await load();
    } catch (e) {
      setErr(String(e.message || e));
    }
  };

  const retire = async (id) => {
    setErr("");
    setMsg("");
    try {
      await api.retireBoard(id);
      setMsg(`已撤 #${id}`);
      await load();
    } catch (e) {
      setErr(String(e.message || e));
    }
  };

  const saveTimeout = async () => {
    setErr("");
    setMsg("");
    try {
      const res = await api.setTimeout(Number(editId), {
        timeout_sec: Number(editTimeout),
        reason: "人工改超时",
      });
      setMsg(
        res.settled
          ? `改阈值后到点，已按 ${res.board?.arm || "当前臂"} 收口：${res.settled.action}`
          : "改超时已写，本回合未到点或无新动作"
      );
      await load();
    } catch (e) {
      setErr(String(e.message || e));
    }
  };

  return (
    <div className="page">
      <h1>板卡册</h1>
      <p className="sub">
        登记板卡与看门狗超时。闩态列显示的是超时闸口径，不是灯色：到点未收口的板会标「超时待扳」，
        挂缺臂下会标「开闩·挂缺」。
      </p>
      <div className="panel">
        <div className="row">
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="板名" />
          <input
            type="number"
            value={timeoutSec}
            onChange={(e) => setTimeoutSec(e.target.value)}
            style={{ width: 100 }}
          />
          <button onClick={create}>登记板卡</button>
          <button className="ghost" onClick={load}>
            刷新
          </button>
        </div>
        <div className="row">
          <select value={editId} onChange={(e) => setEditId(e.target.value)}>
            <option value="">选板改超时</option>
            {rows.map((b) => (
              <option key={b.id} value={b.id}>
                #{b.id} {b.name}
              </option>
            ))}
          </select>
          <input
            type="number"
            value={editTimeout}
            onChange={(e) => setEditTimeout(e.target.value)}
            style={{ width: 100 }}
          />
          <button className="ghost" disabled={!editId} onClick={saveTimeout}>
            改超时（同一事务收口）
          </button>
        </div>
        {err && <div className="err">{err}</div>}
        {msg && <div className="ok">{msg}</div>}
      </div>
      <div className="panel">
        <table>
          <thead>
            <tr>
              <th>ID</th>
              <th>名称</th>
              <th>超时</th>
              <th>闩态</th>
              <th>闸口径</th>
              <th>到点</th>
              <th>写口</th>
              <th>世代</th>
              <th>最后喂狗</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}>
                <td className="mono">{r.id}</td>
                <td>{r.name}</td>
                <td className="mono">{r.timeout_sec}s</td>
                <td>
                  <span className={`tag ${r.latch_state === "开闩" ? "open" : "tripped"}`}>{r.latch_state}</span>
                </td>
                <td>
                  <span className={`tag ${r.counts_as_open ? "open" : "tripped"}`}>{r.gate_state}</span>
                </td>
                <td className="mono">{r.overdue ? "已到点" : "未到"}</td>
                <td className="mono">{r.write_allowed ? "可试" : "禁写"}</td>
                <td className="mono">{r.feed_generation}</td>
                <td className="mono">{r.last_feed_at}</td>
                <td>
                  <button className="ghost" onClick={() => retire(r.id)}>
                    撤册
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

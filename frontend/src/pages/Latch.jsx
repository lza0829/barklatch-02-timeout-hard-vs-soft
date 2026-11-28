import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Latch() {
  const [boards, setBoards] = useState([]);
  const [events, setEvents] = useState([]);
  const [runs, setRuns] = useState([]);
  const [cmp, setCmp] = useState(null);
  const [replay, setReplay] = useState(null);
  const [boardId, setBoardId] = useState(1);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");

  const load = async () => {
    setErr("");
    try {
      const b = await api.boards();
      setBoards(b);
      setEvents(await api.latchEvents());
      setRuns(await api.gateRuns());
    } catch (e) {
      setErr(String(e.message || e));
    }
  };

  const loadCmp = async () => {
    try {
      setCmp(await api.compareArms(Number(boardId)));
    } catch (e) {
      setErr(String(e.message || e));
    }
  };

  useEffect(() => {
    load();
  }, []);

  useEffect(() => {
    if (boardId) loadCmp();
  }, [boardId]);

  const trip = async () => {
    setErr("");
    setMsg("");
    try {
      const res = await api.trip({ board_id: Number(boardId), reason: "超时未喂" });
      setMsg(`已扳闩：缺口#${res.miss_ledger_id} 待补，窗#${res.window_id}`);
      await load();
      await loadCmp();
    } catch (e) {
      setErr(String(e.message || e));
    }
  };

  const recover = async () => {
    setErr("");
    setMsg("");
    try {
      const res = await api.recover({ board_id: Number(boardId), reason: "人工恢复" });
      setMsg(`已恢复，世代→${res.generation}，关窗${res.windows_closed}扇`);
      await load();
      await loadCmp();
    } catch (e) {
      setErr(String(e.message || e));
    }
  };

  const doReplay = async (runId) => {
    setErr("");
    setReplay(null);
    try {
      const res = await api.replayRun(runId);
      setReplay(res);
    } catch (e) {
      setErr(String(e.message || e));
    }
  };

  const armTag = (v) => (v ? "open" : "tripped");

  return (
    <div className="page">
      <h1>复位闩</h1>
      <p className="sub">
        超时抵达与扳闩收口在同一事务：整笔扳闩并开复位窗、挂待补缺口，任何一步失败退回扳前快照。
        读侧超时后是否算开闩可按闸记录重放。
      </p>
      <div className="panel">
        <div className="row">
          <select value={boardId} onChange={(e) => setBoardId(Number(e.target.value))}>
            {boards.map((b) => (
              <option key={b.id} value={b.id}>
                #{b.id} {b.name} · {b.gate_state}
              </option>
            ))}
          </select>
          <button className="danger" onClick={trip}>
            扳闩
          </button>
          <button onClick={recover}>恢复开闩</button>
          <button className="ghost" onClick={load}>
            刷新
          </button>
        </div>
        {err && <div className="err">{err}</div>}
        {msg && <div className="ok">{msg}</div>}
      </div>

      {cmp && (
        <div className="panel">
          <h3>两臂对照（同一「到点未恢」夹具）· 当前全局臂：{cmp.当前全局臂}</h3>
          <p className="sub" style={{ margin: "0 0 10px" }}>
            到点：{cmp.overdue ? "是" : "否"} · 结论相反：{cmp.结论相反 ? "是（写口命运分叉）" : "否"}
          </p>
          <div className="arm-grid">
            {["硬扳", "挂缺"].map((arm) => {
              const a = cmp[arm];
              return (
                <div key={arm} className="arm-card">
                  <div className="arm-head">{arm}</div>
                  <div className="arm-line">
                    闩后：<span className={`tag ${armTag(a.counts_as_open)}`}>{a.latch_after}</span>
                  </div>
                  <div className="arm-line">
                    写口：<span className={`tag ${armTag(a.write_allowed)}`}>{a.write_allowed ? "可试成" : "必失败"}</span>
                  </div>
                  <div className="arm-line">挂缺：{a.would_open_gap ? "本次新挂" : "无需/已有"}</div>
                  <div className="arm-verdict">{a.verdict}</div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {replay && (
        <div className="panel">
          <h3>重放 闸记录#{replay.run_id}</h3>
          <p className="sub" style={{ margin: "0 0 8px" }}>
            臂 {replay.臂} · 结局 {replay.结局} · 一致性：
            <span className={`tag ${replay.一致 ? "open" : "tripped"}`}>{replay.一致 ? "一致" : "不一致"}</span>
          </p>
          <pre className="mono" style={{ whiteSpace: "pre-wrap", color: "#cbb79a", margin: 0 }}>
            {JSON.stringify({ 当时判定: replay.当时判定, 重算: replay.重算, 输入: replay.输入 }, null, 2)}
          </pre>
        </div>
      )}

      <div className="panel">
        <h3>闸记录（可重放）</h3>
        <table>
          <thead>
            <tr>
              <th>ID</th>
              <th>板</th>
              <th>臂</th>
              <th>结局</th>
              <th>闩前→后</th>
              <th>算开闩</th>
              <th>写口</th>
              <th>评估时刻</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {runs.map((r) => (
              <tr key={r.id}>
                <td className="mono">{r.id}</td>
                <td className="mono">{r.board_id}</td>
                <td>{r.arm}</td>
                <td>{r.outcome}</td>
                <td className="mono">
                  {r.latch_before}→{r.latch_after}
                </td>
                <td>
                  <span className={`tag ${armTag(r.counts_as_open)}`}>{r.counts_as_open ? "是" : "否"}</span>
                </td>
                <td>
                  <span className={`tag ${armTag(r.write_allowed)}`}>{r.write_allowed ? "可试" : "禁写"}</span>
                </td>
                <td className="mono">{r.evaluated_at}</td>
                <td>
                  <button className="ghost" onClick={() => doReplay(r.id)}>
                    重放
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="panel">
        <h3>闩事件</h3>
        <table>
          <thead>
            <tr>
              <th>ID</th>
              <th>板</th>
              <th>动作</th>
              <th>世代</th>
              <th>详情</th>
              <th>时间</th>
            </tr>
          </thead>
          <tbody>
            {events.map((e) => (
              <tr key={e.id}>
                <td className="mono">{e.id}</td>
                <td className="mono">{e.board_id}</td>
                <td>{e.action}</td>
                <td className="mono">{e.generation}</td>
                <td>{e.detail}</td>
                <td className="mono">{e.at}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

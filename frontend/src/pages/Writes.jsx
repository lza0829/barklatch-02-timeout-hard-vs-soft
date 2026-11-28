import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Writes() {
  const [boards, setBoards] = useState([]);
  const [rows, setRows] = useState([]);
  const [boardId, setBoardId] = useState(1);
  const [payload, setPayload] = useState("cfg=1");
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [receipt, setReceipt] = useState(null);

  const load = async () => {
    setErr("");
    try {
      setBoards(await api.boards());
      setRows(await api.writes());
    } catch (e) {
      setErr(String(e.message || e));
    }
  };

  useEffect(() => {
    load();
  }, []);

  const tryWrite = async () => {
    setErr("");
    setMsg("");
    setReceipt(null);
    try {
      const res = await api.tryWrite({ board_id: Number(boardId), payload });
      setMsg(`写成（${res.board_view?.gate_state}）`);
      setReceipt(res);
      await load();
    } catch (e) {
      setErr(String(e.message || e));
      setReceipt(e.receipt || null);
      await load();
    }
  };

  const cur = boards.find((b) => b.id === Number(boardId));

  return (
    <div className="page">
      <h1>业务写口</h1>
      <p className="sub">
        写口命运由超时闸决定：硬扳臂到点后必失败并留拒写回执；挂缺臂到点后仍可按开闩试成，
        但需以「挂缺」口径显示。拒写回执会落库，不会因 409 被回滚吃掉。
      </p>
      <div className="panel">
        <div className="row">
          <select value={boardId} onChange={(e) => setBoardId(Number(e.target.value))}>
            {boards.map((b) => (
              <option key={b.id} value={b.id}>
                #{b.id} {b.name}
              </option>
            ))}
          </select>
          <input value={payload} onChange={(e) => setPayload(e.target.value)} style={{ minWidth: 180 }} />
          <button onClick={tryWrite}>试写</button>
          <button className="ghost" onClick={load}>
            刷新
          </button>
        </div>
        {cur && (
          <div className="row" style={{ gap: 14 }}>
            <span>
              闸口径：<span className={`tag ${cur.counts_as_open ? "open" : "tripped"}`}>{cur.gate_state}</span>
            </span>
            <span>
              写口：<span className={`tag ${cur.write_allowed ? "open" : "tripped"}`}>{cur.write_allowed ? "可试" : "禁写"}</span>
            </span>
            <span>
              到点：<span className="mono">{cur.overdue ? "已到点" : "未到"}</span>
            </span>
          </div>
        )}
        {err && <div className="err">{err}</div>}
        {msg && <div className="ok">{msg}</div>}
        {receipt && (
          <div className="arm-card" style={{ marginTop: 8 }}>
            <div className="arm-head">回执 #{receipt.id} · {receipt.result}</div>
            <div className="arm-line">原因：{receipt.note}</div>
            <div className="arm-line">载荷：<span className="mono">{receipt.payload}</span></div>
          </div>
        )}
      </div>
      <div className="panel">
        <table>
          <thead>
            <tr>
              <th>ID</th>
              <th>板</th>
              <th>载荷</th>
              <th>结果</th>
              <th>备注</th>
              <th>时间</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}>
                <td className="mono">{r.id}</td>
                <td className="mono">{r.board_id}</td>
                <td className="mono">{r.payload}</td>
                <td>
                  <span className={`tag ${r.result === "写成" ? "open" : "tripped"}`}>{r.result}</span>
                </td>
                <td>{r.note}</td>
                <td className="mono">{r.at}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

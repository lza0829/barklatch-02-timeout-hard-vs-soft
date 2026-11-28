import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Align() {
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");

  const load = async () => {
    setErr("");
    try {
      setData(await api.align());
    } catch (e) {
      setErr(String(e.message || e));
    }
  };

  useEffect(() => {
    load();
  }, []);

  return (
    <div className="page">
      <h1>对读屏</h1>
      <p className="sub">
        板卡册、复位窗、漏喂台账、写口、闸记录五路取自同一口径。若到点未收口或闩开却残留开窗，
        会落在「口径告警」里，绝不静默。
      </p>
      <div className="panel">
        <div className="row">
          <button className="ghost" onClick={load}>
            刷新对读
          </button>
          {data && (
            <span>
              全局臂：<span className="tag tripped">{data.全局臂}</span>
            </span>
          )}
        </div>
        {err && <div className="err">{err}</div>}
        {data && data.口径告警?.length > 0 && (
          <div className="err">口径告警：{data.口径告警.join("；")}</div>
        )}
        {data && data.口径告警?.length === 0 && <div className="ok">五路口径一致</div>}
      </div>
      {data && (
        <>
          <div className="panel">
            <h3>板卡投影</h3>
            <table>
              <thead>
                <tr>
                  <th>ID</th>
                  <th>名称</th>
                  <th>闩态</th>
                  <th>闸口径</th>
                  <th>到点</th>
                  <th>算开闩</th>
                  <th>写口</th>
                  <th>世代</th>
                  <th>最后喂狗</th>
                </tr>
              </thead>
              <tbody>
                {data.板卡投影?.map((b) => (
                  <tr key={b.id}>
                    <td className="mono">{b.id}</td>
                    <td>{b.name}</td>
                    <td>
                      <span className={`tag ${b.latch_state === "开闩" ? "open" : "tripped"}`}>{b.latch_state}</span>
                    </td>
                    <td>
                      <span className={`tag ${b.counts_as_open ? "open" : "tripped"}`}>{b.gate_state}</span>
                    </td>
                    <td className="mono">{b.overdue ? "已到点" : "未到"}</td>
                    <td className="mono">{b.counts_as_open ? "是" : "否"}</td>
                    <td className="mono">{b.write_allowed ? "可试" : "禁写"}</td>
                    <td className="mono">{b.feed_generation}</td>
                    <td className="mono">{b.last_feed_at}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="panel">
            <h3>开窗投影 · {data.开窗投影?.length || 0}</h3>
            <table>
              <thead>
                <tr>
                  <th>ID</th>
                  <th>板</th>
                  <th>状态</th>
                  <th>禁写</th>
                  <th>开窗</th>
                  <th>关窗</th>
                </tr>
              </thead>
              <tbody>
                {(data.开窗投影 || []).map((w) => (
                  <tr key={w.id}>
                    <td className="mono">{w.id}</td>
                    <td className="mono">{w.board_id}</td>
                    <td>
                      <span className={`tag ${w.status === "开窗" ? "tripped" : "open"}`}>{w.status}</span>
                    </td>
                    <td className="mono">{w.forbid_write ? "是" : "否"}</td>
                    <td className="mono">{w.opened_at}</td>
                    <td className="mono">{w.closes_at || "-"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="panel">
            <h3>待补漏喂 · {data.待补漏喂?.length || 0}</h3>
            <table>
              <thead>
                <tr>
                  <th>ID</th>
                  <th>板</th>
                  <th>详情</th>
                </tr>
              </thead>
              <tbody>
                {(data.待补漏喂 || []).map((m) => (
                  <tr key={m.id}>
                    <td className="mono">{m.id}</td>
                    <td className="mono">{m.board_id}</td>
                    <td>{m.detail}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="panel">
            <h3>近闸记录</h3>
            <table>
              <thead>
                <tr>
                  <th>ID</th>
                  <th>板</th>
                  <th>臂</th>
                  <th>结局</th>
                  <th>算开闩</th>
                  <th>写口</th>
                  <th>评估时刻</th>
                </tr>
              </thead>
              <tbody>
                {(data.近闸记录 || []).map((r) => (
                  <tr key={r.id}>
                    <td className="mono">{r.id}</td>
                    <td className="mono">{r.board_id}</td>
                    <td>{r.arm}</td>
                    <td>{r.outcome}</td>
                    <td className="mono">{r.counts_as_open ? "是" : "否"}</td>
                    <td className="mono">{r.write_allowed ? "可试" : "禁写"}</td>
                    <td className="mono">{r.evaluated_at}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}

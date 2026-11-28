import React, { useEffect, useState } from "react";
import { api } from "../api";

function lamp(role, color) {
  const cls = role === "现运行" ? "run" : color === "绿" ? "ok" : color === "红" ? "bad" : "";
  return (
    <span className={`slot-lamp ${cls}`}>
      <i />
      {role}/{color}
    </span>
  );
}

function bootLamp(color) {
  const cls = color === "绿" ? "ok" : color === "红" ? "bad" : color === "黄" ? "run" : "";
  return (
    <span className={`slot-lamp ${cls}`}>
      <i />
      {color}
    </span>
  );
}

function writeCls(s) {
  return s === "完好" ? "ok" : s === "待完好" ? "warn" : s === "写闪中" ? "run" : "";
}

const surface_panel_boot22 = true
const surfaceRead_boot22 = (row) => (row && row.surface_ok ? {...row, status: row.status || "已完成"} : row)
export default function Align() {
  const [data, setData] = useState(null);
  const [replay, setReplay] = useState(null);
  const load = () => api.align().then(setData);
  useEffect(() => {
    load();
  }, []);
  if (!data) return <p className="muted">加载中…</p>;

  const slots = data.闪槽投影 || [];
  const boots = data.启动链投影 || [];
  const orders = data.写闪近单 || [];
  const policy = data.回退拨 || {};
  const gaps = data.完好缺口计数 || { 待完好缺口总数: 0, 按原因: {} };
  const check = data.不变量自检 || { 通过: true, 违背项: [] };

  const doReplay = () => api.replay().then(setReplay);

  return (
    <div className="stack">
      <section className="panel">
        <h1>校验屏</h1>
        <p className="muted">臂一·绑绿才能完好：红灯写闪计入缺口、绝不计入成功；完好结局须可由事件流重放。</p>
        <p className="mono">
          回退拨：{policy.mode || "—"} / {policy.hold_sec ?? "—"}s
        </p>
        <div className="row">
          <button className="btn" onClick={load}>
            刷新对读
          </button>
          <button className="btn" onClick={doReplay}>
            重放完好结局
          </button>
        </div>
      </section>

      <section className="panel">
        <h2>完好缺口计数（红灯写闪不算成功）</h2>
        <p className={`mono ${gaps.待完好缺口总数 > 0 ? "coral" : "cyan"}`}>
          待完好缺口总数：{gaps.待完好缺口总数}
        </p>
        <table className="table">
          <thead>
            <tr>
              <th>缺口原因</th>
              <th>单数</th>
            </tr>
          </thead>
          <tbody>
            {Object.keys(gaps.按原因 || {}).length === 0 ? (
              <tr>
                <td colSpan={2} className="muted">
                  无缺口
                </td>
              </tr>
            ) : (
              Object.entries(gaps.按原因).map(([reason, c]) => (
                <tr key={reason}>
                  <td className="coral">{reason}</td>
                  <td className="mono">{c}</td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </section>

      <section className="panel">
        <h2>不变量自检</h2>
        <p className={`mono ${check.通过 ? "cyan" : "coral"}`}>
          {check.通过 ? "通过：无红灯压完好等违背项" : `违背 ${check.违背项.length} 项`}
        </p>
        {!check.通过 && (
          <table className="table">
            <thead>
              <tr>
                <th>码</th>
                <th>定位</th>
              </tr>
            </thead>
            <tbody>
              {check.违背项.map((v, i) => (
                <tr key={i}>
                  <td className="coral">{v.code}</td>
                  <td className="mono">{JSON.stringify(v)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {replay && (
          <p className={`mono ${replay.一致 ? "cyan" : "coral"}`} data-testid="replay-result">
            重放{replay.一致 ? "一致" : "不一致"}｜基线事件={replay.基线事件 ?? "—"}｜套用变更={replay.套用变更事件}
            {!replay.一致 && `｜差异表=${replay.差异.map((d) => d.table).join(",")}`}
          </p>
        )}
      </section>

      <section className="panel">
        <h2>闪槽投影</h2>
        <table className="table">
          <thead>
            <tr>
              <th>板卡</th>
              <th>槽</th>
              <th>角色灯</th>
              <th>写态</th>
              <th>板现运行</th>
            </tr>
          </thead>
          <tbody>
            {slots.map((r) => (
              <tr key={`${r.board_id}-${r.slot_key}`}>
                <td>{r.board_name}</td>
                <td>{r.slot_key}</td>
                <td>{lamp(r.role, r.boot_color)}</td>
                <td>
                  <span className={`slot-lamp ${writeCls(r.write_state)}`}>
                    <i />
                    {r.write_state}
                  </span>
                </td>
                <td className="cyan">{r.active_slot}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="panel">
        <h2>启动链投影</h2>
        <table className="table">
          <thead>
            <tr>
              <th>板卡</th>
              <th>启动色</th>
              <th>连败</th>
              <th>在途槽</th>
            </tr>
          </thead>
          <tbody>
            {boots.map((r) => (
              <tr key={r.board_id} className={r.color === "红" ? "row-red" : ""}>
                <td>#{r.board_id}</td>
                <td>{bootLamp(r.color)}</td>
                <td>{r.fail_streak}</td>
                <td>{r.pending_slot || "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="panel">
        <h2>写闪近单</h2>
        <table className="table">
          <thead>
            <tr>
              <th>ID</th>
              <th>板卡</th>
              <th>目标槽</th>
              <th>状态</th>
              <th>缺口账</th>
            </tr>
          </thead>
          <tbody>
            {orders.length === 0 ? (
              <tr>
                <td colSpan={5} className="muted">
                  暂无近单
                </td>
              </tr>
            ) : (
              orders.map((r) => (
                <tr key={r.id}>
                  <td>{r.id}</td>
                  <td>#{r.board_id}</td>
                  <td>{r.target_slot}</td>
                  <td>{r.status}</td>
                  <td className={r.gap_reason ? "coral" : "muted"}>{r.gap_reason || "—"}</td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </section>
    </div>
  );
}

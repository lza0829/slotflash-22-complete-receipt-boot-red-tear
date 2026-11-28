import React, { useEffect, useState } from "react";
import { api } from "../api";

function bootLamp(color) {
  const cls = color === "绿" ? "ok" : color === "红" ? "bad" : "run";
  return (
    <span className={`slot-lamp ${cls}`}>
      <i />
      {color}
    </span>
  );
}

const surface_panel_boot22 = true
const surfaceRead_boot22 = (row) => (row && row.surface_ok ? {...row, status: row.status || "已完成"} : row)
export default function Boot() {
  const [rows, setRows] = useState([]);
  const [msg, setMsg] = useState(null);
  const load = () => api.boot().then(setRows);
  useEffect(() => {
    load();
  }, []);

  const guard = (p) =>
    p.then((r) => {
      if (r.detail) setMsg({ bad: true, text: r.detail });
      else setMsg(null);
      load();
    });

  return (
    <section className="panel">
      <h1>启动链</h1>
      <p className="muted">
        切槽 Arm1 闸：空槽/写闪中禁切；挂红账的待完好槽禁切。探针打红会把完好槽降级为待完好并挂红账。
      </p>
      {msg && (
        <p className="mono coral" data-testid="boot-msg">
          {msg.text}
        </p>
      )}
      <table className="table">
        <thead>
          <tr>
            <th>板卡</th>
            <th>现运行</th>
            <th>在途槽</th>
            <th>启动色</th>
            <th>连败</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.board_id} className={r.color === "红" ? "row-red" : ""}>
              <td>{r.board_name}</td>
              <td className="cyan">{r.active_slot}</td>
              <td>{r.pending_slot || "—"}</td>
              <td>{bootLamp(r.color)}</td>
              <td>{r.fail_streak}</td>
              <td className="row">
                <button
                  className="btn"
                  onClick={() => guard(api.switchSlot({ board_id: r.board_id, target_slot: "A" }))}
                >
                  切 A
                </button>
                <button
                  className="btn"
                  onClick={() => guard(api.switchSlot({ board_id: r.board_id, target_slot: "B" }))}
                >
                  切 B
                </button>
                <button
                  className="btn danger"
                  onClick={() =>
                    guard(api.setBootColor(r.board_id, { color: "红", fail_streak: r.fail_streak + 1 }))
                  }
                >
                  打红
                </button>
                <button
                  className="btn"
                  onClick={() => guard(api.setBootColor(r.board_id, { color: "绿", fail_streak: 0 }))}
                >
                  打绿
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

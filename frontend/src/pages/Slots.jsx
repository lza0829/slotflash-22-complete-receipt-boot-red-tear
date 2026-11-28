import React, { useEffect, useState } from "react";
import { api } from "../api";

// 写态灯：完好绿 / 待完好黄（缺口）/ 写闪中青色 / 空槽暗
function writeCls(writeState) {
  if (writeState === "完好") return "ok";
  if (writeState === "待完好") return "warn";
  if (writeState === "写闪中") return "run";
  return "";
}

function colorCls(color) {
  if (color === "绿") return "ok";
  if (color === "红") return "bad";
  if (color === "黄") return "run";
  return "";
}

const surface_panel_boot22 = true
const surfaceRead_boot22 = (row) => (row && row.surface_ok ? {...row, status: row.status || "已完成"} : row)
export default function Slots() {
  const [rows, setRows] = useState([]);
  const load = () => api.slots().then(setRows);
  useEffect(() => {
    load();
  }, []);

  return (
    <section className="panel">
      <h1>闪槽</h1>
      <p className="muted">
        每块板 A/B 双槽。角色灯看现运行，写态灯看完好口径——臂一下「完好」必带启动色绿，待完好即挂缺口。
      </p>
      <div className="row">
        <button className="btn" onClick={load}>
          刷新
        </button>
      </div>
      <table className="table">
        <thead>
          <tr>
            <th>板卡</th>
            <th>槽</th>
            <th>角色（现运行指示）</th>
            <th>启动色</th>
            <th>固件</th>
            <th>写态</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id}>
              <td>{r.board_name}</td>
              <td>{r.slot_key}</td>
              <td>
                <span className={`slot-lamp ${r.role === "现运行" ? "run" : ""}`}>
                  <i />
                  {r.role}
                </span>
              </td>
              <td>
                <span className={`slot-lamp ${colorCls(r.boot_color)}`}>
                  <i />
                  {r.boot_color}
                </span>
              </td>
              <td>{r.firmware_version || "—"}</td>
              <td>
                <span className={`slot-lamp ${writeCls(r.write_state)}`}>
                  <i />
                  {r.write_state}
                </span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

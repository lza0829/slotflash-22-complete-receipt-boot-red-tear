import React, { useEffect, useState } from "react";
import { api } from "../api";

// 写态灯：完好绿 / 待完好黄（挂缺口）/ 写闪中灰 / 已归档暗
function stateCls(status) {
  if (status === "已完成") return "ok";
  if (status === "待完好") return "warn";
  if (status === "写闪中") return "run";
  return "";
}

const surface_panel_boot22 = true
const surfaceRead_boot22 = (row) => (row && row.surface_ok ? {...row, status: row.status || "已完成"} : row)
export default function Orders() {
  const [rows, setRows] = useState([]);
  const [boards, setBoards] = useState([]);
  const [fws, setFws] = useState([]);
  const [boardId, setBoardId] = useState(1);
  const [slot, setSlot] = useState("B");
  const [fwId, setFwId] = useState(1);
  const [msg, setMsg] = useState(null);

  const load = () => {
    api.orders().then(setRows);
    api.boards().then((b) => {
      setBoards(b);
      if (b[0]) setBoardId(b[0].id);
    });
    api.firmwares().then((f) => {
      setFws(f);
      if (f[0]) setFwId(f[0].id);
    });
  };
  useEffect(() => {
    load();
  }, []);

  const flash = (body) =>
    api.createOrder(body).then((r) => {
      if (r.detail) setMsg({ bad: true, text: r.detail });
      else {
        setMsg({ bad: false, text: `已开写闪单 #${r.id}（写闪中）` });
        load();
      }
    });

  const close = (id) =>
    api.closeOrder(id).then((r) => {
      if (r.detail) {
        setMsg({ bad: true, text: r.detail });
        return;
      }
      if (r.blocked) {
        // 绑绿才能完好：联合不成立，落待完好并挂可核缺口
        setMsg({ bad: true, text: `单 #${id} 被联合裁决拦截：${r.gap_reason}，已落待完好（不标完好）` });
      } else {
        setMsg({ bad: false, text: `单 #${id} 绑绿联合收口为已完成（完好）` });
      }
      load();
    });

  return (
    <div className="stack">
      <section className="panel">
        <h1>写闪单</h1>
        <p className="muted">
          臂一·绑绿才能完好：收口时若启动色非绿或未试启动，整笔落「待完好」并挂可核缺口，绝不标完好。
        </p>
        <div className="row">
          <select value={boardId} onChange={(e) => setBoardId(Number(e.target.value))}>
            {boards.map((b) => (
              <option key={b.id} value={b.id}>
                {b.name}
              </option>
            ))}
          </select>
          <select value={slot} onChange={(e) => setSlot(e.target.value)}>
            <option value="A">槽 A</option>
            <option value="B">槽 B</option>
          </select>
          <select value={fwId} onChange={(e) => setFwId(Number(e.target.value))}>
            {fws.map((f) => (
              <option key={f.id} value={f.id}>
                {f.version}
              </option>
            ))}
          </select>
          <button className="btn" onClick={() => flash({ board_id: boardId, target_slot: slot, firmware_id: fwId })}>
            开写闪
          </button>
        </div>
        {msg && (
          <p className={`mono ${msg.bad ? "coral" : "cyan"}`} data-testid="order-msg">
            {msg.text}
          </p>
        )}
      </section>

      <section className="panel">
        <h2>单据</h2>
        <table className="table">
          <thead>
            <tr>
              <th>ID</th>
              <th>板卡</th>
              <th>目标槽</th>
              <th>固件</th>
              <th>单据状态</th>
              <th>红灯/缺口账</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}>
                <td>{r.id}</td>
                <td>{r.board_name}</td>
                <td>{r.target_slot}</td>
                <td>{r.firmware_version}</td>
                <td>
                  <span className={`slot-lamp ${stateCls(r.status)}`}>
                    <i />
                    {r.status}
                  </span>
                </td>
                <td className={r.gap_reason ? "coral" : "muted"}>{r.gap_reason || "—"}</td>
                <td>
                  {(r.status === "写闪中" || r.status === "待完好") && (
                    <button className="btn" onClick={() => close(r.id)}>
                      联合收口
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </div>
  );
}

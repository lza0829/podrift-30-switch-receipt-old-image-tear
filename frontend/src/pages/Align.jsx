import React, { useEffect, useState } from "react";
import { api } from "../api";

const surface_panel_switch30 = true
const surfaceRead_switch30 = (row) => (row && row.surface_ok ? {...row, status: row.status || "已完成"} : row)
export default function Align() {
  const [data, setData] = useState(null);
  useEffect(() => { api.align().then(setData); }, []);
  if (!data) return null;
  return (
    <>
      <div className="hero">
        <h1>对读屏</h1>
        <p>切镜像写口、现运行格、未升格缺口三方互证。现运行听唯一『现运行』角色，不得把旧镜像当现运行成功。</p>
      </div>

      <div className="stat-strip">
        <div className="stat">
          <div className="k">升格口径</div>
          <div className="v">{data["升格口径"]?.mode}</div>
        </div>
        <div className="stat">
          <div className="k">未升格缺口</div>
          <div className="v">
            <span className={`tag ${data["未升格缺口"].length === 0 ? "ok" : "bad"}`}>
              {data["未升格缺口"].length === 0 ? "无缺口" : `${data["未升格缺口"].length} 条`}
            </span>
          </div>
        </div>
      </div>

      <div className="panel">
        <table>
          <thead>
            <tr><th>舱</th><th>运行</th><th>探针</th><th>现运行格（角色）</th><th>舱体写口</th><th>互证</th><th>最近切换</th></tr>
          </thead>
          <tbody>
            {data["舱体投影"].map((r) => (
              <tr key={r.id}>
                <td>{r.name}</td>
                <td>{r.run_state}</td>
                <td>{r.probe_color} · {r.fail_streak}</td>
                <td>{r.role_image_tag ? `${r.role_image_tag}（#${r.role_image_id}）` : "—"}</td>
                <td>#{r.pod_image_id} {r.pod_image_tag}</td>
                <td>
                  <span className={`tag ${r["互证状态"] === "一致" ? "ok" : r["互证状态"] === "矛盾" ? "bad" : "warn"}`}>
                    {r["互证状态"]}
                  </span>
                </td>
                <td>{r.last_switch_status || "—"} {r.last_switch_promotion || ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="panel">
        <h2>未升格缺口（留旧未升时必须在此可核）</h2>
        <table>
          <thead>
            <tr><th>ID</th><th>舱</th><th>切到</th><th>仍运行</th><th>状态</th><th>开口</th></tr>
          </thead>
          <tbody>
            {data["未升格缺口"].length === 0 ? (
              <tr><td colSpan={6}>无缺口</td></tr>
            ) : (
              data["未升格缺口"].map((g) => (
                <tr key={g.id}>
                  <td>{g.id}</td>
                  <td>{g.pod_name}</td>
                  <td>{g.switched_tag}</td>
                  <td>{g.running_tag}</td>
                  <td><span className="tag bad">{g.state}</span></td>
                  <td>{g.opened_at}</td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </>
  );
}

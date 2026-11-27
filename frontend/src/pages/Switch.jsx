import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Switch() {
  const [policy, setPolicy] = useState(null);
  const [roles, setRoles] = useState([]);
  const [gaps, setGaps] = useState([]);
  const [orders, setOrders] = useState([]);
  const [images, setImages] = useState([]);
  const [pods, setPods] = useState([]);
  const [sel, setSel] = useState({}); // pod_id -> target_image_id
  const [msg, setMsg] = useState("");

  const load = () =>
    Promise.all([
      api.switchPolicy(),
      api.roles(),
      api.gaps(),
      api.switchOrders(),
      api.images(),
      api.pods(),
    ]).then(([p, r, g, o, i, pd]) => {
      setPolicy(p);
      setRoles(r);
      setGaps(g);
      setOrders(o);
      setImages(i);
      setPods(pd);
    });

  useEffect(() => { load(); }, []);

  const runningOf = (podId) => roles.find((r) => r.pod_id === podId && r.role === "现运行");

  const doSwitch = (podId) => {
    const target = Number(sel[podId]);
    if (!target) {
      setMsg("先选择目标镜像");
      return;
    }
    api.switchImage({ pod_id: podId, target_image_id: target }).then((res) => {
      setMsg(res.错误 ? `拒切：${res.错误}` : `${res.status}｜${res.promotion}｜现运行镜像=${res.running_image_id}`);
      load();
    });
  };

  return (
    <>
      <div className="hero">
        <h1>切镜像升格</h1>
        <p>切镜像与角色升格同笔成败。读侧现运行格以唯一『现运行』角色为准，未升格缺口必须可核。</p>
      </div>

      <div className="stat-strip">
        <div className="stat">
          <div className="k">升格口径（已落臂锁定）</div>
          <div className="v">{policy?.mode} <small>{policy?.locked_at}</small></div>
        </div>
        <div className="stat">
          <div className="k">未升格缺口</div>
          <div className="v">
            <span className={`tag ${gaps.length === 0 ? "ok" : "bad"}`}>{gaps.length === 0 ? "无缺口" : `${gaps.length} 条未升格`}</span>
          </div>
        </div>
      </div>

      <div className="panel">
        <table>
          <thead>
            <tr><th>舱</th><th>现运行格（角色）</th><th>舱体写口 image_id</th><th>互证</th><th>切到新镜像</th><th></th></tr>
          </thead>
          <tbody>
            {pods.map((p) => {
              const running = runningOf(p.id);
              const consistent = running && running.image_id === p.image_id;
              return (
                <tr key={p.id}>
                  <td>{p.name}</td>
                  <td>
                    {running ? `${running.image_name}:${running.image_tag}` : "—"}
                    <span className="tag ok">现运行</span>
                  </td>
                  <td>{p.image_id}</td>
                  <td>
                    <span className={`tag ${consistent ? "ok" : "bad"}`}>{consistent ? "一致" : "矛盾"}</span>
                  </td>
                  <td>
                    <select value={sel[p.id] || ""} onChange={(e) => setSel({ ...sel, [p.id]: e.target.value })}>
                      <option value="">选择镜像…</option>
                      {images.map((im) => (
                        <option key={im.id} value={im.id}>
                          {im.id}｜{im.name}:{im.tag}（{im.pull_state}）
                        </option>
                      ))}
                    </select>
                  </td>
                  <td><button className="btn" onClick={() => doSwitch(p.id)}>切镜像</button></td>
                </tr>
              );
            })}
          </tbody>
        </table>
        {msg && <p>{msg}</p>}
      </div>

      <div className="panel">
        <h2>角色轨（现运行唯一，其余降旧）</h2>
        <table>
          <thead>
            <tr><th>舱</th><th>镜像</th><th>角色</th><th>起始</th></tr>
          </thead>
          <tbody>
            {roles.map((r) => (
              <tr key={`${r.pod_id}-${r.image_id}`}>
                <td>{r.pod_name}</td>
                <td>{r.image_name}:{r.image_tag}</td>
                <td><span className={`tag ${r.role === "现运行" ? "ok" : "warn"}`}>{r.role}</span></td>
                <td>{r.since_at}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="panel">
        <h2>未升格缺口（保旧口径才会有记录；严格升新臂恒空）</h2>
        <table>
          <thead>
            <tr><th>ID</th><th>舱</th><th>切到镜像</th><th>仍运行镜像</th><th>状态</th><th>开口时间</th></tr>
          </thead>
          <tbody>
            {gaps.length === 0 ? (
              <tr><td colSpan={6}>无缺口——切镜像均已同笔升新</td></tr>
            ) : (
              gaps.map((g) => (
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

      <div className="panel">
        <h2>切镜像写口单</h2>
        <table>
          <thead>
            <tr><th>ID</th><th>舱</th><th>旧镜像</th><th>目标</th><th>状态</th><th>升格</th><th>说明</th><th>时间</th></tr>
          </thead>
          <tbody>
            {orders.map((o) => (
              <tr key={o.id}>
                <td>{o.id}</td>
                <td>{o.pod_id}</td>
                <td>{o.from_image_id ?? "—"}</td>
                <td>{o.target_image_id}</td>
                <td><span className={`tag ${o.status === "已完成" ? "ok" : "bad"}`}>{o.status}</span></td>
                <td>{o.promotion}</td>
                <td>{o.note}</td>
                <td>{o.created_at}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

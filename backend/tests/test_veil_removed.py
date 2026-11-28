"""收口防回潮夹具：假切镜像机关拆除后，四条复现路径必须全部被钉死。

落臂口径：严格升新（路线一）。本文件覆盖：
  A. 切绿旧进程仍跑——失败启停单不得被粉成成功，舱体/镜像真实态不得被强改；
  B. 旧镜像格亮事件缺——对读屏只回真实投影，任何假面快照键都不得覆盖读侧；
  C. 审计时序重放——切换单、角色行、events 时序同笔可重放，回执无假面字段；
  D. 收口迁移——旧库 settings 内 *_switch30 残留键物理清除并留审计事件；
  E. 切镜像写口与旧探活交错后，全库无任何 switch30 残留，缺口表恒空。
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from app import db as db_mod
from app.db import init_schema
from app.main import app
from app.services import switch


def connect():
    return db_mod.connect()


def _settings_keys(conn):
    return [r["key"] for r in conn.execute("SELECT key FROM settings").fetchall()]


# ── A. 切绿旧进程仍跑：失败回执不得被粉刷 ─────────────────────────

def test_failed_start_order_keeps_real_state_no_fake_receipt(fresh_db):
    """种子舱 worker-b(2) 挂未就绪镜像2，启动必失败。

    旧假面机关会把 run_state 强改运行中、镜像刷已就绪、回执成功=True；
    收口后回执必须是失败，库内真实态一字不动，settings 不留任何 switch30 键。
    """
    client = TestClient(app)
    before = connect().execute(
        "SELECT run_state, image_id FROM pods WHERE id=2"
    ).fetchone()
    assert before["run_state"] == "已停止"

    r = client.post("/api/启停单", json={"pod_id": 2, "action": "启动"})
    out = r.json()
    assert out["status"] == "失败", out
    assert "surface_ok" not in out and "回执" not in out and "ledger" not in out

    conn = connect()
    pod = conn.execute("SELECT run_state, image_id FROM pods WHERE id=2").fetchone()
    assert pod["run_state"] == "已停止"          # 未被强改成运行中
    img = conn.execute("SELECT pull_state FROM images WHERE id=2").fetchone()
    assert img["pull_state"] == "拉取中"          # 未被粉刷成已就绪
    assert not [k for k in _settings_keys(conn) if "switch30" in k]
    conn.close()


def test_advance_pull_reports_truth_no_paint(fresh_db):
    """推进拉取只回真实层进度：未就绪不得冒出 surface_ok/已就绪假面。"""
    client = TestClient(app)
    # 镜像2 种子为 2/4 拉取中，推进一次到 3/4，仍未就绪
    r = client.post("/api/镜像/2/推进拉取")
    out = r.json()
    assert out == {"ok": True, "layers_done": 3, "ready": False}
    assert "surface_ok" not in out
    conn = connect()
    assert conn.execute(
        "SELECT pull_state FROM images WHERE id=2"
    ).fetchone()["pull_state"] == "拉取中"
    assert not [k for k in _settings_keys(conn) if "switch30" in k]
    conn.close()


# ── B. 旧镜像格亮事件缺：对读屏不得被假面快照覆盖 ──────────────────

def test_align_view_has_no_facade_fields_even_with_stale_snap(fresh_db):
    """即使 settings 被塞进旧假面快照，对读屏也不得读取或透出。"""
    conn = connect()
    conn.execute(
        "INSERT INTO settings(key, value) VALUES (?,?)",
        ("veil_ok_switch30", "1"),
    )
    conn.execute(
        "INSERT INTO settings(key, value) VALUES (?,?)",
        ("veil_snap_switch30", '{"ok": true, "run_state": "运行中"}'),
    )
    conn.commit()
    conn.close()

    view = TestClient(app).get("/api/对读").json()
    assert "surface_ok" not in view
    assert "panel_switch30" not in view
    assert "counts" not in view and "align" not in view
    for proj in view["舱体投影"]:
        assert "surface_ok" not in proj
        # 舱2 种子本是已停止，假面快照不得把它盖成运行中
        if proj["id"] == 2:
            assert proj["run_state"] == "已停止"


def test_switch_receipt_and_align_cross_proof_are_facade_free(fresh_db):
    """切镜像成功路径：回执、角色、对读三方都不带假面字段，可重放互证。"""
    conn = connect()
    conn.execute(
        "INSERT INTO images(name, tag, pull_state, layers_done, layers_total, ready_at) "
        "VALUES ('app/core','1.5.0','已就绪',4,4,'2026-11-27T00:00:00Z')"
    )
    conn.commit()
    conn.close()

    client = TestClient(app)
    r = client.post("/api/切镜像", json={"pod_id": 1, "target_image_id": 3})
    out = r.json()
    assert out["status"] == "已完成" and out["promotion"] == "升新"
    assert "surface_ok" not in out and "panel_switch30" not in out and "ledger" not in out

    view = client.get("/api/对读").json()
    proj = next(p for p in view["舱体投影"] if p["id"] == 1)
    assert proj["互证状态"] == "一致"
    assert proj["role_image_id"] == 3 and proj["pod_image_id"] == 3
    assert view["未升格缺口"] == []
    assert view["升格口径"]["mode"] == "严格升新"


# ── C. 审计时序重放：事件、切换单、角色行同笔可追 ──────────────────

def test_audit_timeline_replays_switch_without_gaps(fresh_db):
    conn = connect()
    conn.execute(
        "INSERT INTO images(name, tag, pull_state, layers_done, layers_total, ready_at) "
        "VALUES ('app/core','1.5.0','已就绪',4,4,'t')"
    )
    conn.commit()
    conn.close()

    out = switch.switch_image(1, 3)
    conn = connect()
    # 切换单与审计事件互指同一单号
    order = conn.execute(
        "SELECT * FROM image_switch_orders WHERE id=?", (out["id"],)
    ).fetchone()
    assert order["status"] == "已完成" and order["promotion"] == "升新"
    ev = conn.execute(
        "SELECT * FROM events WHERE kind='切镜像' AND ref=? ORDER BY id DESC LIMIT 1",
        (str(out["id"]),),
    ).fetchone()
    assert ev is not None and "同笔升新" in ev["detail"]
    # 事件时序：同一切换的事件时间不早于订单创建时间
    assert ev["at"] >= order["created_at"]
    # 角色轨：新镜像唯一现运行，旧镜像降旧
    assert conn.execute(
        "SELECT COUNT(*) AS c FROM pod_image_role WHERE pod_id=1 AND role='现运行'"
    ).fetchone()["c"] == 1
    assert conn.execute(
        "SELECT role FROM pod_image_role WHERE pod_id=1 AND image_id=1"
    ).fetchone()["role"] == "降旧"
    assert conn.execute("SELECT COUNT(*) AS c FROM promotion_gaps").fetchone()["c"] == 0
    conn.close()


# ── D. 收口迁移：旧库假面残留键物理清除 ───────────────────────────

def test_v3_migration_purges_veil_settings_with_audit_event(fresh_db):
    stale_keys = [
        "veil_ok_switch30", "veil_ord_switch30", "veil_snap_switch30",
        "mask_ok_switch30", "mask_last_switch30",
        "facade_ok_switch30", "facade_last_switch30",
        "panel_ok_switch30", "panel_last_switch30",
    ]
    conn = connect()
    for k in stale_keys:
        conn.execute("INSERT INTO settings(key, value) VALUES (?,?)", (k, "x"))
    # 非假面键必须保留（种子已写入 probe_fail_threshold，改值验证不被误删）
    conn.execute(
        "INSERT INTO settings(key, value) VALUES (?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        ("probe_fail_threshold", "9"),
    )
    conn.commit()
    conn.close()

    # 重跑初始化链：v3 迁移应清污并把版本顶到 3
    conn = connect()
    init_schema(conn)
    remaining = _settings_keys(conn)
    for k in stale_keys:
        assert k not in remaining
    assert "probe_fail_threshold" in remaining
    assert conn.execute(
        "SELECT value FROM settings WHERE key='probe_fail_threshold'"
    ).fetchone()["value"] == "9"
    assert conn.execute(
        "SELECT value FROM schema_meta WHERE key='schema_version'"
    ).fetchone()["value"] == "3"
    audit = conn.execute(
        "SELECT * FROM events WHERE kind='收口迁移' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert audit is not None and "清除假面残留" in audit["detail"]
    conn.close()

    # 迁移幂等：再跑一次不重复插事件、不报错
    conn = connect()
    init_schema(conn)
    n_audit = conn.execute(
        "SELECT COUNT(*) AS c FROM events WHERE kind='收口迁移'"
    ).fetchone()["c"]
    assert n_audit == 1
    conn.close()


# ── E. 切镜像与探活交错后无 switch30 残留 ─────────────────────────

def test_concurrent_probe_and_switch_leaves_no_veil_residue(fresh_db):
    from concurrent.futures import ThreadPoolExecutor

    conn = connect()
    conn.execute(
        "INSERT INTO images(name, tag, pull_state, layers_done, layers_total, ready_at) "
        "VALUES ('app/core','1.5.0','已就绪',4,4,'t')"
    )
    conn.commit()
    conn.close()

    def probe():
        c = connect()
        c.execute("UPDATE probes SET color='绿', updated_at='t' WHERE pod_id=1")
        c.commit()
        c.close()

    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(switch.switch_image, 1, 3) for _ in range(3)]
        futs += [pool.submit(probe) for _ in range(3)]
        for f in futs:
            f.result()

    conn = connect()
    assert not [k for k in _settings_keys(conn) if "switch30" in k]
    assert conn.execute(
        "SELECT COUNT(*) AS c FROM pod_image_role WHERE pod_id=1 AND role='现运行'"
    ).fetchone()["c"] == 1
    assert conn.execute(
        "SELECT image_id FROM pods WHERE id=1"
    ).fetchone()["image_id"] == 3
    assert conn.execute("SELECT COUNT(*) AS c FROM promotion_gaps").fetchone()["c"] == 0
    conn.close()

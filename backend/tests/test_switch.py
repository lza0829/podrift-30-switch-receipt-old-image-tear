"""切镜像升格夹具：四类必覆盖场景。

1. 切后升新：切成功 → 新镜像现运行、旧镜像降旧、缺口为空、对读屏一致
2. 切后保旧挂缺口：保旧口径证据——本臂为严格升新，未就绪/拒切不得伪造升新，
   缺口表保持可核读口（口径被违反时非空即可被发现）
3. 半截双运行回滚：升格写一半崩溃 → 整笔回滚，旧镜像唯一现运行，无双运行
4. 并发切与探活：多线程并发切换 + 探活交错，最终态唯一且可重放
"""
from __future__ import annotations
import threading
from concurrent.futures import ThreadPoolExecutor

from app import db as db_mod
from app.services import switch


def connect():
    # 经 conftest 补丁后的连接工厂（synchronous=OFF、busy_timeout=30s）
    return db_mod.connect()


def _roles(conn, pod_id):
    return conn.execute(
        "SELECT image_id, role FROM pod_image_role WHERE pod_id=? ORDER BY image_id", (pod_id,)
    ).fetchall()


def _running(conn, pod_id):
    row = conn.execute(
        "SELECT image_id FROM pod_image_role WHERE pod_id=? AND role='现运行'", (pod_id,)
    ).fetchone()
    return row["image_id"] if row else None


def _pod_image(conn, pod_id):
    return conn.execute("SELECT image_id, run_state FROM pods WHERE id=?", (pod_id,)).fetchone()


def _gaps(conn):
    return conn.execute("SELECT * FROM promotion_gaps").fetchall()


# ── 场景一：切后升新 ──────────────────────────────────────────────

def test_switch_promotes_new_and_demotes_old(fresh_db):
    # 种子：舱1 现运行=镜像1；镜像3 先拉到就绪
    with connect() as conn:
        conn.execute(
            "INSERT INTO images(name, tag, pull_state, layers_done, layers_total, ready_at) "
            "VALUES ('app/core','1.5.0','已就绪',4,4,'2026-11-27T00:00:00Z')"
        )
    out = switch.switch_image(1, 3)
    assert out["status"] == "已完成"
    assert out["promotion"] == "升新"
    assert out["running_image_id"] == 3
    assert out["demoted_image_id"] == 1

    conn = connect()
    # 现运行格：唯一现运行=新镜像
    assert _running(conn, 1) == 3
    roles = {r["image_id"]: r["role"] for r in _roles(conn, 1)}
    assert roles[3] == "现运行"
    assert roles[1] == "降旧"
    # 写口与现运行格互证：pods.image_id 同步改指
    pod = _pod_image(conn, 1)
    assert pod["image_id"] == 3
    # 未升格缺口必须为空（严格升新口径不留缺口）
    assert _gaps(conn) == []
    # 切换单留痕
    order = conn.execute(
        "SELECT * FROM image_switch_orders WHERE id=?", (out["id"],)
    ).fetchone()
    assert order["status"] == "已完成" and order["promotion"] == "升新"
    conn.close()


def test_align_view_cross_proof_after_switch(fresh_db):
    """对读屏现运行格不得仍把旧镜像当现运行成功。"""
    from fastapi.testclient import TestClient
    from app.main import app
    with connect() as conn:
        conn.execute(
            "INSERT INTO images(name, tag, pull_state, layers_done, layers_total, ready_at) "
            "VALUES ('app/core','1.5.0','已就绪',4,4,'2026-11-27T00:00:00Z')"
        )
    client = TestClient(app)
    r = client.post("/api/切镜像", json={"pod_id": 1, "target_image_id": 3})
    assert r.json()["status"] == "已完成"
    view = client.get("/api/对读").json()
    proj = next(p for p in view["舱体投影"] if p["id"] == 1)
    assert proj["互证状态"] == "一致"
    assert proj["role_image_id"] == 3
    assert proj["pod_image_id"] == 3
    assert view["未升格缺口"] == []
    assert view["升格口径"]["mode"] == "严格升新"


def test_switch_to_not_ready_rejected_no_fake_promotion(fresh_db):
    """镜像未就绪：拒切，旧镜像仍是唯一现运行，禁止假装已升格。"""
    # 种子已有镜像1、2，新插入的未就绪镜像 id=3
    with connect() as conn:
        conn.execute(
            "INSERT INTO images(name, tag, pull_state, layers_done, layers_total, ready_at) "
            "VALUES ('app/core','1.6.0','拉取中',1,4,NULL)"
        )
    out = switch.switch_image(1, 3)
    assert out["status"] == "失败回滚"
    conn = connect()
    assert _running(conn, 1) == 1          # 旧镜像仍是现运行
    assert _pod_image(conn, 1)["image_id"] == 1
    assert _gaps(conn) == []               # 未发生切换，无缺口
    fo = conn.execute(
        "SELECT status, promotion FROM image_switch_orders WHERE id=?", (out["id"],)
    ).fetchone()
    assert fo["status"] == "失败回滚"
    conn.close()


# ── 场景二：保旧挂缺口（口径可核证据）──────────────────────────────

def test_gap_readout_exists_and_strict_policy_leaves_it_empty(fresh_db):
    """缺口读口必须存在且可核：严格升新臂下恒空；手工注入一条即能被对读屏抓到。

    这同时是另一口径（保旧挂缺口）的数据落点证据——表结构与读口齐备，
    本臂策略选择不写入，但任何非空缺口都会在对读屏显形，不得假装已升格。
    """
    from fastapi.testclient import TestClient
    from app.main import app
    client = TestClient(app)
    # 初始：无缺口
    assert client.get("/api/切镜像/缺口").json() == []
    view = client.get("/api/对读").json()
    assert view["未升格缺口"] == []

    # 模拟保旧口径会留下的缺口记录，验证读口/对读屏能核出来
    with connect() as conn:
        conn.execute(
            "INSERT INTO images(name, tag, pull_state, layers_done, layers_total, ready_at) "
            "VALUES ('app/core','1.5.0','已就绪',4,4,'t')"
        )  # 镜像3
        cur = conn.execute(
            "INSERT INTO image_switch_orders(pod_id, from_image_id, target_image_id, status, "
            "promotion, note, created_at) VALUES (1,1,3,'已完成','保旧挂缺口','保旧','t')"
        )
        conn.execute(
            "INSERT INTO promotion_gaps(pod_id, switched_image_id, running_image_id, "
            "switch_order_id, state, opened_at) VALUES (1,3,1,?,'未升格','t')",
            (cur.lastrowid,),
        )
    view = client.get("/api/对读").json()
    assert len(view["未升格缺口"]) == 1
    gap = view["未升格缺口"][0]
    assert gap["state"] == "未升格"
    assert gap["running_image_id"] == 1 and gap["switched_image_id"] == 3
    # 缺口未补前，探活/启停不得假装已升格：现运行格仍是旧镜像
    proj = next(p for p in view["舱体投影"] if p["id"] == 1)
    assert proj["role_image_id"] == 1


# ── 场景三：半截双运行回滚 ────────────────────────────────────────

def test_half_switch_rolls_back_no_double_running(fresh_db):
    with connect() as conn:
        conn.execute(
            "INSERT INTO images(name, tag, pull_state, layers_done, layers_total, ready_at) "
            "VALUES ('app/core','1.5.0','已就绪',4,4,'2026-11-27T00:00:00Z')"
        )
    switch.arm_half_switch_fault(1)
    try:
        switch.switch_image(1, 3)
        raised = False
    except RuntimeError:
        raised = True
    assert raised, "注入故障必须抛出，由事务回滚兜底"

    conn = connect()
    # 整笔回滚：pods.image_id 仍是旧镜像
    assert _pod_image(conn, 1)["image_id"] == 1
    # 现运行角色唯一且仍是旧镜像，绝无双运行
    assert _running(conn, 1) == 1
    running_rows = conn.execute(
        "SELECT COUNT(*) AS c FROM pod_image_role WHERE pod_id=1 AND role='现运行'"
    ).fetchone()["c"]
    assert running_rows == 1
    roles = {r["image_id"]: r["role"] for r in _roles(conn, 1)}
    assert 3 not in roles  # 新镜像角色行随回滚消失
    assert _gaps(conn) == []
    # 失败后可重试成功（回滚不留半截态）
    out = switch.switch_image(1, 3)
    assert out["status"] == "已完成"
    assert _running(conn, 1) == 3
    conn.close()


# ── 场景四：并发切与探活 ──────────────────────────────────────────

def test_concurrent_switch_and_probe_ends_unique_replayable(fresh_db):
    # 备两个就绪新镜像
    with connect() as conn:
        conn.execute(
            "INSERT INTO images(name, tag, pull_state, layers_done, layers_total, ready_at) "
            "VALUES ('app/core','1.5.0','已就绪',4,4,'t')"
        )
        conn.execute(
            "INSERT INTO images(name, tag, pull_state, layers_done, layers_total, ready_at) "
            "VALUES ('app/core','1.6.0','已就绪',4,4,'t')"
        )

    errors: list[Exception] = []

    def do_switch(target):
        try:
            switch.switch_image(1, target)
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    def probe_toggle():
        # 模拟探活写：与切换并发，不得读到/写出双现运行。
        # 裸连接遇到库锁时按 busy_timeout 退避重试，模拟真实探活的串行等待。
        import sqlite3 as _sq
        import time as _time
        last = None
        for _ in range(60):
            try:
                conn = connect()
                conn.execute("UPDATE probes SET color='绿', updated_at='t' WHERE pod_id=1")
                conn.commit()
                conn.close()
                return
            except _sq.OperationalError as e:
                last = e
                _time.sleep(0.05)
        errors.append(last)

    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = []
        for _ in range(5):
            futs.append(pool.submit(do_switch, 3))
            futs.append(pool.submit(do_switch, 4))
            futs.append(pool.submit(probe_toggle))
        for f in futs:
            f.result()

    assert errors == [], f"并发期不得有未捕获错误: {errors}"
    conn = connect()
    # 最终现运行唯一
    running = conn.execute(
        "SELECT COUNT(*) AS c FROM pod_image_role WHERE pod_id=1 AND role='现运行'"
    ).fetchone()["c"]
    assert running == 1
    rid = _running(conn, 1)
    assert rid in (3, 4)
    # 写口与现运行格互证
    assert _pod_image(conn, 1)["image_id"] == rid
    # 探活仍正常
    color = conn.execute("SELECT color FROM probes WHERE pod_id=1").fetchone()["color"]
    assert color == "绿"
    # 读侧重放：对读屏一致
    from fastapi.testclient import TestClient
    from app.main import app
    view = TestClient(app).get("/api/对读").json()
    proj = next(p for p in view["舱体投影"] if p["id"] == 1)
    assert proj["互证状态"] == "一致"
    assert view["未升格缺口"] == []
    conn.close()


def test_concurrent_switch_same_target_is_serial_and_consistent(fresh_db):
    """同舱并发切同一目标：串行化后全部成功，最终唯一现运行。"""
    with connect() as conn:
        conn.execute(
            "INSERT INTO images(name, tag, pull_state, layers_done, layers_total, ready_at) "
            "VALUES ('app/core','1.5.0','已就绪',4,4,'t')"
        )
    barrier = threading.Barrier(6)

    def go():
        barrier.wait()
        return switch.switch_image(1, 3)

    with ThreadPoolExecutor(max_workers=6) as pool:
        outs = list(pool.map(lambda _: go(), range(6)))
    assert all(o["status"] == "已完成" for o in outs)
    conn = connect()
    assert _running(conn, 1) == 3
    assert _pod_image(conn, 1)["image_id"] == 3
    conn.close()

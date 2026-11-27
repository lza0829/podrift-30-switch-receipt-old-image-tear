"""切镜像与角色升格域。

落臂口径（锁定后不得再切换）：严格升新
  切镜像与角色升格同笔成败——切成功则新镜像角色=现运行、旧镜像=降旧；
  读侧现运行格必须与 pod_image_role 的现运行行一致，不得仍把旧镜像当现运行。
未升格缺口表在本口径下保持为空：任何"切了但没升新"都判失败并整笔回滚，
缺口仅在另一口径（保旧挂缺口，本臂不启用）下才会落记录。
"""
from __future__ import annotations
import threading
from app.db import db
from app.services.common import now_iso, rows

# 每舱一把进程内互斥：并发切/探活串行化，SQLite 写锁兜底跨连接竞争
_POD_LOCKS: dict[int, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()

# 测试用故障注入：在角色升格写一半时抛错，验证整笔回滚、杜绝双运行
_FAULT_AFTER_POD_UPDATE: set[int] = set()  # pod_id 集合，触发一次后自动摘除


def _pod_lock(pod_id: int) -> threading.Lock:
    with _LOCKS_GUARD:
        lk = _POD_LOCKS.get(pod_id)
        if lk is None:
            lk = threading.Lock()
            _POD_LOCKS[pod_id] = lk
        return lk


def arm_half_switch_fault(pod_id: int) -> None:
    """夹具专用：令该舱下一次切换在 pods 改指后、角色升格前炸掉。"""
    _FAULT_AFTER_POD_UPDATE.add(pod_id)


def get_switch_policy() -> dict:
    with db() as conn:
        return dict(conn.execute("SELECT * FROM switch_policy WHERE id=1").fetchone())


def list_roles() -> list[dict]:
    with db() as conn:
        return rows(
            conn.execute(
                """
                SELECT r.pod_id, p.name AS pod_name, r.image_id, i.name AS image_name,
                       i.tag AS image_tag, r.role, r.since_at
                FROM pod_image_role r
                JOIN pods p ON p.id = r.pod_id
                JOIN images i ON i.id = r.image_id
                ORDER BY r.pod_id, r.role DESC
                """
            )
        )


def list_gaps() -> list[dict]:
    with db() as conn:
        return rows(
            conn.execute(
                """
                SELECT g.*, p.name AS pod_name, i.tag AS switched_tag, j.tag AS running_tag
                FROM promotion_gaps g
                JOIN pods p ON p.id = g.pod_id
                LEFT JOIN images i ON i.id = g.switched_image_id
                LEFT JOIN images j ON j.id = g.running_image_id
                ORDER BY g.id
                """
            )
        )


def list_switch_orders() -> list[dict]:
    with db() as conn:
        return rows(conn.execute("SELECT * FROM image_switch_orders ORDER BY id DESC"))


def _record_event(conn, kind: str, ref: str, detail: str) -> None:
    conn.execute(
        "INSERT INTO events(kind, ref, detail, at) VALUES (?,?,?,?)",
        (kind, ref, detail, now_iso()),
    )


def switch_image(pod_id: int, target_image_id: int) -> dict:
    """切镜像写口：与角色升格同一事务、同一成败。

    严格升新口径：
      - 目标镜像必须已就绪，否则拒单（不动任何状态）；
      - 目标即现运行：幂等成功；
      - 切换中任何一步失败 → 整笔回滚，旧镜像仍是唯一现运行，无半截双运行；
      - 成功后 pods.image_id、现运行角色行、切换单三者互证一致。
    """
    with _pod_lock(pod_id):
        return _switch_in_tx(pod_id, target_image_id)


def _switch_in_tx(pod_id: int, target_image_id: int) -> dict:
    # db() 上下文包住整笔：异常即 rollback，角色升格与切镜像同生共死
    with db() as conn:
        # BEGIN IMMEDIATE 立即拿写锁，并发切/探活在库层串行，杜绝各自读到旧态
        conn.execute("BEGIN IMMEDIATE")
        pod = conn.execute("SELECT * FROM pods WHERE id=?", (pod_id,)).fetchone()
        if not pod:
            conn.execute("ROLLBACK")
            return {"错误": "舱体不存在"}
        target = conn.execute("SELECT * FROM images WHERE id=?", (target_image_id,)).fetchone()
        if not target:
            conn.execute("ROLLBACK")
            return {"错误": "目标镜像不存在"}
        if target["pull_state"] != "已就绪":
            conn.execute("ROLLBACK")
            return _fail_order(conn, pod_id, pod["image_id"], target_image_id, "目标镜像未就绪，拒切")

        old_image_id = pod["image_id"]
        if old_image_id == target_image_id:
            conn.execute("ROLLBACK")  # 无写意，退事务；另开一笔记幂等单
            return _idempotent_order(pod_id, target_image_id)

        running_role = conn.execute(
            "SELECT image_id FROM pod_image_role WHERE pod_id=? AND role='现运行'", (pod_id,)
        ).fetchone()
        role_image_id = running_role["image_id"] if running_role else None
        if role_image_id is not None and role_image_id != old_image_id:
            # 写口、现运行格已经互相矛盾：拒绝在脏态上继续切
            conn.execute("ROLLBACK")
            return _fail_order(
                conn, pod_id, old_image_id, target_image_id,
                f"现运行格({role_image_id})与舱体现运行({old_image_id})不一致，拒切",
            )

        # 1) 切镜像写口：pods.image_id 改指新镜像
        conn.execute("UPDATE pods SET image_id=? WHERE id=?", (target_image_id, pod_id))

        # 故障注入点：模拟写一半进程崩溃
        if pod_id in _FAULT_AFTER_POD_UPDATE:
            _FAULT_AFTER_POD_UPDATE.discard(pod_id)
            raise RuntimeError("注入故障：角色升格前崩溃，事务必须回滚")

        # 2) 角色升格（与上一步同笔）：旧镜像降旧、新镜像现运行，全库唯一
        if old_image_id is not None:
            conn.execute(
                "UPDATE pod_image_role SET role='降旧', since_at=? WHERE pod_id=? AND image_id=?",
                (now_iso(), pod_id, old_image_id),
            )
        conn.execute(
            """
            INSERT INTO pod_image_role(pod_id, image_id, role, since_at)
            VALUES (?,?, '现运行', ?)
            ON CONFLICT(pod_id, image_id) DO UPDATE SET role='现运行', since_at=excluded.since_at
            """,
            (pod_id, target_image_id, now_iso()),
        )

        # 3) 同笔落切换单：升新
        cur = conn.execute(
            """
            INSERT INTO image_switch_orders
              (pod_id, from_image_id, target_image_id, status, promotion, note, created_at)
            VALUES (?,?,?,?, '升新', ?, ?)
            """,
            (pod_id, old_image_id, target_image_id, "已完成", "切镜像与角色升格同笔完成", now_iso()),
        )
        order_id = cur.lastrowid

        # 4) 同笔自检：现运行角色全库唯一且等于新镜像，否则整笔回滚
        dup = conn.execute(
            "SELECT COUNT(*) AS c FROM pod_image_role WHERE pod_id=? AND role='现运行'", (pod_id,)
        ).fetchone()["c"]
        pod_now = conn.execute("SELECT image_id FROM pods WHERE id=?", (pod_id,)).fetchone()["image_id"]
        if dup != 1 or pod_now != target_image_id:
            raise RuntimeError(f"升格自检失败：现运行行数={dup}, 舱体现运行={pod_now}")

        _record_event(
            conn, "切镜像", str(order_id),
            f"舱{pod_id} 镜像 {old_image_id}→{target_image_id} 同笔升新，旧镜像降旧",
        )
        # with db() 退出时 commit；任何异常都走 rollback
        return {
            "id": order_id,
            "status": "已完成",
            "promotion": "升新",
            "pod_id": pod_id,
            "running_image_id": target_image_id,
            "demoted_image_id": old_image_id,
        }


def _idempotent_order(pod_id: int, image_id: int) -> dict:
    with db() as conn:
        cur = conn.execute(
            """
            INSERT INTO image_switch_orders
              (pod_id, from_image_id, target_image_id, status, promotion, note, created_at)
            VALUES (?,?,?, '已完成', '升新', '目标即现运行，幂等无操作', ?)
            """,
            (pod_id, image_id, image_id, now_iso()),
        )
        _record_event(conn, "切镜像", str(cur.lastrowid), f"舱{pod_id} 目标镜像 {image_id} 即现运行，幂等")
        return {
            "id": cur.lastrowid,
            "status": "已完成",
            "promotion": "升新",
            "pod_id": pod_id,
            "running_image_id": image_id,
            "demoted_image_id": None,
        }


def _fail_order(conn, pod_id: int, from_image_id, target_image_id: int, note: str) -> dict:
    # 调用方已 ROLLBACK 前置事务；这里独立一笔记失败单，状态不得污染舱体/角色
    with db() as fail_conn:
        cur = fail_conn.execute(
            """
            INSERT INTO image_switch_orders
              (pod_id, from_image_id, target_image_id, status, promotion, note, created_at)
            VALUES (?,?,?, '失败回滚', '升新', ?, ?)
            """,
            (pod_id, from_image_id, target_image_id, note, now_iso()),
        )
        _record_event(fail_conn, "切镜像", str(cur.lastrowid), f"舱{pod_id} 切换失败：{note}")
        return {"id": cur.lastrowid, "status": "失败回滚", "promotion": "升新", "note": note}

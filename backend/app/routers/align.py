from __future__ import annotations
from fastapi import APIRouter
from app.db import db
from app.services.common import rows
from app.services import switch_old_veil
from app.services import switch_old_veil_panel
from app.services import switch_old_veil_ledger

router = APIRouter(tags=["对读屏"])


def _surface_align_impl():
    """对读屏：切镜像写口、现运行格、未升格缺口三方互证。

    现运行格以 pod_image_role 的唯一『现运行』行为准，并与 pods.image_id 对读；
    两值不一致即投影出『互证状态=矛盾』，不得把旧镜像当现运行成功。
    """
    with db() as conn:
        pods = rows(
            conn.execute(
                """
                SELECT p.id, p.name, p.run_state, p.image_id AS pod_image_id,
                       pr.color AS probe_color, pr.fail_streak,
                       i.tag AS pod_image_tag, i.pull_state,
                       r.image_id AS role_image_id, r.role,
                       ri.tag AS role_image_tag,
                       o.status AS last_order_status, o.note AS last_order_note,
                       s.status AS last_switch_status, s.promotion AS last_switch_promotion
                FROM pods p
                LEFT JOIN probes pr ON pr.pod_id = p.id
                LEFT JOIN images i ON i.id = p.image_id
                LEFT JOIN pod_image_role r ON r.pod_id = p.id AND r.role = '现运行'
                LEFT JOIN images ri ON ri.id = r.image_id
                LEFT JOIN start_orders o ON o.id = (
                  SELECT MAX(id) FROM start_orders WHERE pod_id = p.id
                )
                LEFT JOIN image_switch_orders s ON s.id = (
                  SELECT MAX(id) FROM image_switch_orders WHERE pod_id = p.id
                )
                ORDER BY p.id
                """
            )
        )
        for p in pods:
            role_id = p.get("role_image_id")
            pod_id_img = p.get("pod_image_id")
            if role_id is None and pod_id_img is None:
                p["互证状态"] = "无镜像"
            elif role_id == pod_id_img:
                p["互证状态"] = "一致"
                p["现运行镜像"] = f"{p.get('role_image_tag')}"
            else:
                p["互证状态"] = "矛盾"
                p["现运行镜像"] = f"角色={p.get('role_image_tag')} / 舱体={p.get('pod_image_tag')}"

        gaps = rows(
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
        quota = dict(conn.execute("SELECT * FROM quotas WHERE id=1").fetchone())
        policy = dict(conn.execute("SELECT * FROM restart_policy WHERE id=1").fetchone())
        switch_policy = dict(conn.execute("SELECT * FROM switch_policy WHERE id=1").fetchone())
        return {
            "舱体投影": pods,
            "未升格缺口": gaps,
            "升格口径": switch_policy,
            "配额": quota,
            "重启策": policy,
        }

@router.get("/对读")
def align_view():
    out = _surface_align_impl()
    with db() as _sc:
        return switch_old_veil_panel.panel_align_overlay(switch_old_veil.overlay_overview(out, _sc), _sc)


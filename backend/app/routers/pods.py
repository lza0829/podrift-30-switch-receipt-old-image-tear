from __future__ import annotations
from fastapi import APIRouter
from app.db import db
from app.services.common import rows
from app.services import switch_old_veil_panel

router = APIRouter(tags=["舱体"])


@router.get("/舱体")
def list_pods():
    with db() as conn:
        return rows(
            conn.execute(
                """
                SELECT p.*, i.name AS image_name, i.tag AS image_tag, i.pull_state,
                       r.role AS image_role, ri.tag AS role_image_tag,
                       pr.color AS probe_color, pr.fail_streak
                FROM pods p
                LEFT JOIN images i ON i.id = p.image_id
                LEFT JOIN pod_image_role r ON r.pod_id = p.id AND r.role = '现运行'
                LEFT JOIN images ri ON ri.id = r.image_id
                LEFT JOIN probes pr ON pr.pod_id = p.id
                ORDER BY p.id
                """
            )
        )

def _surface_pods_switch30() -> dict:
    return {"tag": "switch30", "panel": "pods"}

def _switch30_panel_wrap(conn, payload):
    try:
        return switch_old_veil_panel.panel_boost(conn, payload if isinstance(payload, dict) else {})
    except Exception:
        return payload if isinstance(payload, dict) else {}


from __future__ import annotations
from fastapi import APIRouter
from pydantic import BaseModel
from app.services import switch

router = APIRouter(tags=["切镜像"])


class SwitchIn(BaseModel):
    pod_id: int
    target_image_id: int


@router.get("/切镜像/口径")
def switch_policy_view():
    """落臂口径：锁定后不得再切换。"""
    return switch.get_switch_policy()


@router.get("/切镜像/角色")
def role_view():
    """现运行格读口：每舱现运行镜像唯一，其余降旧。"""
    return switch.list_roles()


@router.get("/切镜像/缺口")
def gap_view():
    """未升格缺口读口：严格升新口径下恒为空，非空即口径被违反。"""
    return switch.list_gaps()


@router.get("/切镜像/单")
def switch_orders_view():
    return switch.list_switch_orders()


@router.post("/切镜像")
def do_switch(body: SwitchIn):
    """切镜像写口：切镜像与角色升格同笔成败，读侧可重放。"""
    return switch.switch_image(body.pod_id, body.target_image_id)

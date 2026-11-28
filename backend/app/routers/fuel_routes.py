"""燃油补给处置路由：停用船舶待核、预约复核、到岸交接、出库追溯。

这些接口把“补给站看到的遗留状态”和“一次处置动作”分开：

- GET  看板/单船待核：哪些油品未出库、哪些到岸待签；
- POST 复核预约、交接保留单、到岸交接、核给出库单；
- GET  出库单追溯与船舶使用资格。

动作统一返回 `{ ok, message, entry, details }`，拒绝原因放在 `message`，
调用方不需要根据 HTTP 状态码猜业务结论。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body

from app.services import fuel_ops
from app.schemas import ActionResult

router = APIRouter(prefix="/api/fuel", tags=["燃油补给处置"])


def _action(ok: bool, message: str, entry: dict[str, Any] | None = None,
            details: dict[str, Any] | None = None) -> ActionResult:
    return ActionResult(ok=ok, message=message, entry=entry, details=details)


@router.get("/pending")
def supply_pending() -> dict[str, Any]:
    """补给待核看板：停用船舶未出库、到岸待签、待交接的油品汇总。"""
    return fuel_ops.supply_pending_workbench()


@router.get("/vessel/{vessel_id}/pending")
def vessel_supply_pending(vessel_id: int) -> dict[str, Any]:
    """单船补给待核：停用船舶仍在补给站的油品清单。"""
    return fuel_ops.deactivated_vessel_supplies(vessel_id)


@router.get("/vessel/{vessel_id}/eligibility")
def vessel_eligibility(vessel_id: int) -> dict[str, Any]:
    """核验船舶现在还能不能取用补给。"""
    return fuel_ops.vessel_supply_eligibility(vessel_id)


@router.get("/reservation/{reservation_ref}")
def reservation_detail(reservation_ref: str) -> dict[str, Any]:
    reservation = fuel_ops.find_reservation(reservation_ref)
    if reservation is None:
        return {"found": False, "reservation": str(reservation_ref)}
    return {
        "found": True,
        "reservation": fuel_ops._reservation_view(reservation),
        "outbounds": [
            fuel_ops._outbound_view(row)
            for row in fuel_ops.store.rows("fuel_outbound")
            if fuel_ops.as_id(row.get("reservation_id")) == fuel_ops.as_id(reservation.get("id"))
        ],
    }


@router.post("/reservation/{reservation_ref}/review", response_model=ActionResult)
def review_reservation(
    reservation_ref: str,
    values: dict[str, Any] = Body(default_factory=dict),
) -> ActionResult:
    """预约复核：原船停用则改配给同港合格船，并检查交付时段冲突。"""
    result = fuel_ops.review_reservation(reservation_ref, values)
    return _action(result["ok"], result["message"],
                   result.get("reservation"), result)


@router.post("/reservation/{reservation_ref}/handover", response_model=ActionResult)
def handover_reservation(
    reservation_ref: str,
    values: dict[str, Any] = Body(default_factory=dict),
) -> ActionResult:
    """交接补给保留单给实际取用船。"""
    result = fuel_ops.handover_reservation(reservation_ref, values)
    return _action(result["ok"], result["message"],
                   result.get("reservation"), result)


@router.post("/outbound/{outbound_ref}/handover", response_model=ActionResult)
def handover_arrival(
    outbound_ref: str,
    values: dict[str, Any] = Body(default_factory=dict),
) -> ActionResult:
    """到岸交接：核签收材料、实际取用对象和交付时段；失败可按原单重试。"""
    result = fuel_ops.handover_arrival(outbound_ref, values)
    return _action(result["ok"], result["message"],
                   result.get("outbound"), result)


@router.post("/outbound/{outbound_ref}/assign", response_model=ActionResult)
def assign_outbound(
    outbound_ref: str,
    values: dict[str, Any] = Body(default_factory=dict),
) -> ActionResult:
    """把出库单核给唯一一条船。"""
    result = fuel_ops.assign_outbound(outbound_ref, values)
    return _action(result["ok"], result["message"],
                   result.get("outbound"), result)


@router.get("/outbound/{outbound_ref}/trace")
def outbound_trace(outbound_ref: str) -> dict[str, Any]:
    """按出库单追溯到油品、出库量、运输批次和最终记账船舶。"""
    return fuel_ops.outbound_trace(outbound_ref)

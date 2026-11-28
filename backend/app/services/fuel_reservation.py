"""补给保留单领域服务：停用船舶留下的预约，复核后可以改配给同港合格船。"""
from __future__ import annotations

from typing import Any

from app.services import fuel_ops
from app.services.base import BaseModuleService
from app.store import store

REVIEW_ACTIONS = {"复核预约"}
HANDOVER_ACTIONS = {"交接保留单"}
REJECT_ACTIONS = {"驳回预约"}


class FuelReservationService(BaseModuleService):
    MODULE = "fuel_reservation"
    ENTITY = "补给保留单"
    OPERATION_TERM = "复核预约"
    LIST_FIELDS = [
        "保留单号", "油品标号", "预约数量", "补给港口", "预约时段",
        "交接对象", "出库状态", "负责人", "备注说明",
    ]
    REQUIRED_FIELDS = ["保留单号", "油品标号", "预约数量", "补给港口"]
    STATUS_ORDER = ["待复核", "已复核", "已改配", "已交接", "已失效"]
    ACTION_RULES = {
        "复核预约": "已复核",
        "交接保留单": "已交接",
        "驳回预约": "已失效",
        "撤回记录": "已失效",
    }
    NEGATIVE_ACTIONS = ["驳回预约"]
    REF_FIELDS = ["vessel_id", "receiving_vessel_id", "voyage_id"]

    def __init__(self) -> None:
        self._last_details: dict[tuple[int, str], dict[str, Any]] = {}

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super().create_entry(values)
        if entry is not None:
            entry["status"] = "待复核"
            entry["待核"] = True
            entry["出库状态"] = values.get("出库状态") or "未出库"
            receiver = fuel_ops.as_id(values.get("receiving_vessel_id"))
            if receiver is not None:
                entry["接收船"] = fuel_ops.vessel_name(receiver)
        return entry, missing

    # ── 动作：复核/交接由领域编排统一处理，不直接改状态 ──

    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        values = values or {}
        if action in REVIEW_ACTIONS:
            result = fuel_ops.review_reservation(entry_id, values)
        elif action in HANDOVER_ACTIONS:
            result = fuel_ops.handover_reservation(entry_id, values)
        elif action in REJECT_ACTIONS:
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            entry["status"] = "已失效"
            entry["pending"] = False
            entry["abnormal"] = True
            entry["复核结论"] = str(values.get("remark") or "预约复核驳回，保留单失效")
            return entry, "保留单已驳回失效"
        else:
            return super().run_action(entry_id, action, values)

        self._last_details[(entry_id, action)] = result
        if not result["ok"]:
            return None, result["message"]
        return store.find(self.MODULE, entry_id), result["message"]

    def action_detail(self, entry_id: int, action: str) -> dict[str, Any] | None:
        return self._last_details.get((entry_id, action))

    # ── 跨模块读操作 ──

    def get_outbound(self, reservation_id: int) -> list[dict[str, Any]]:
        return [
            row for row in store.rows("fuel_outbound")
            if fuel_ops.as_id(row.get("reservation_id")) == reservation_id
        ]

    def pending_review(self) -> list[dict[str, Any]]:
        return [
            row for row in store.rows(self.MODULE)
            if str(row.get("status")) in {"待复核", "时段冲突", "复核驳回"}
        ]

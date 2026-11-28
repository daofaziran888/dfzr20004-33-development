"""燃油出库单领域服务：一张票对应一车油，只能核给一条船。"""
from __future__ import annotations

from typing import Any

from app.services import fuel_ops
from app.services.base import BaseModuleService
from app.store import store


class FuelOutboundService(BaseModuleService):
    MODULE = "fuel_outbound"
    ENTITY = "燃油出库单"
    OPERATION_TERM = "到岸交接"
    LIST_FIELDS = [
        "出库单号", "油品标号", "出库量", "运输批次", "补给港口",
        "接收船", "到岸时间", "负责人", "备注说明",
    ]
    REQUIRED_FIELDS = ["出库单号", "油品标号", "出库量", "运输批次"]
    STATUS_ORDER = ["未出库", "已装车", "已到岸待签", "已签收", "已失效"]
    ACTION_RULES = {
        "到岸交接": "已到岸待签",
        "签收出库单": "已签收",
        "作废出库单": "已失效",
    }
    NEGATIVE_ACTIONS = ["作废出库单"]
    REF_FIELDS = ["vessel_id", "receiving_vessel_id", "reservation_id"]

    HANDOVER_ACTIONS = {"到岸交接", "签收出库单"}
    VOID_ACTIONS = {"作废出库单"}

    def __init__(self) -> None:
        self._last_details: dict[tuple[int, str], dict[str, Any]] = {}

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super().create_entry(values)
        if entry is not None:
            entry["status"] = values.get("status") or "未出库"
            entry["实际核给"] = fuel_ops.as_id(values.get("receiving_vessel_id"))
            entry["保留单号"] = values.get("保留单号")
        return entry, missing

    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        values = values or {}
        if action in self.HANDOVER_ACTIONS:
            if action == "签收出库单":
                values = {**values, "materials_complete": True}
            result = fuel_ops.handover_arrival(entry_id, values)
        elif action in self.VOID_ACTIONS:
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            if str(entry.get("status")) == "已签收":
                return entry, "已签收的出库单不能作废"
            entry["status"] = "已失效"
            entry["pending"] = False
            entry["abnormal"] = True
            return entry, "出库单已作废"
        else:
            return super().run_action(entry_id, action, values)

        self._last_details[(entry_id, action)] = result
        if not result["ok"]:
            return None, result["message"]
        return store.find(self.MODULE, entry_id), result["message"]

    def action_detail(self, entry_id: int, action: str) -> dict[str, Any] | None:
        return self._last_details.get((entry_id, action))

    def trace(self, entry_id: int) -> dict[str, Any]:
        return fuel_ops.outbound_trace(entry_id)

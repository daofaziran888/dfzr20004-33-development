"""燃油补给领域服务：关联船舶、航次与补给保留单。

加油登记是“实际取用”的最后一步，必须能回答三个问题：
- 是否为停用船舶确认新补给（禁止）；
- 关联的补给保留单是否有效、是否已复核（没有就说明原因）；
- 实际取用的船是否与保留单登记的取用对象一致（不一致要拦下）。
"""
from __future__ import annotations

from typing import Any

from app.services import fuel_ops
from app.services.base import BaseModuleService
from app.store import store


class FuelSupplyService(BaseModuleService):
    MODULE = "fuel_supply"
    ENTITY = "加油记录"
    OPERATION_TERM = "登记加油"
    LIST_FIELDS = ["油品标号", "加油数量", "补给港口", "加油日期", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["油品标号", "加油数量", "补给港口"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"登记加油": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = []

    REF_FIELDS = ["vessel_id", "voyage_id", "reservation_id"]

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super().create_entry(values)
        if entry is not None:
            for field in ("保留单号", "reservation_no"):
                if values.get(field):
                    entry[field] = values[field]
        return entry, missing

    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action != "登记加油":
            return super().run_action(entry_id, action, values)

        check = fuel_ops.validate_registration(entry, values)
        if not check["ok"]:
            entry["abnormal"] = True
            entry["最近校验"] = check["message"]
            return None, check["message"]

        entry["status"] = "已确认"
        entry["pending"] = False
        entry["abnormal"] = False
        entry["最近校验"] = check["message"]
        return entry, check["message"]

    # ── 跨模块读操作 ──

    def get_reservation(self, supply_id: int) -> dict[str, Any] | None:
        entry = store.find(self.MODULE, supply_id)
        if not entry:
            return None
        ref = entry.get("保留单号") or entry.get("reservation_no")
        return fuel_ops.find_reservation(ref) if ref else None

    def action_detail(self, entry_id: int, action: str) -> dict[str, Any] | None:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None
        reservation = self.get_reservation(entry_id)
        return {
            "eligible": not fuel_ops.is_vessel_deactivated(entry.get("vessel_id")),
            "reservation": fuel_ops._reservation_view(reservation) if reservation else None,
        }

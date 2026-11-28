"""停用船舶补给处置测试：待核、预约复核、到岸交接、出库追溯与登记校验。

这些用例覆盖同一条业务链：

    停用船舶（赣江顺达04号）
      ├─ FRSV-0001：尚未装车的 120 升预约 → 预约复核 → 改配同港合格船
      └─ FRSV-0002 / FOUT-0001：已到岸的 120 升油车 → 到岸交接 → 按出库单记账

每个用例开始前把内存仓库恢复成示例数据，避免用例之间互相污染。
"""
from __future__ import annotations

import copy

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.seed import SEED_ROWS
from app.store import store

client = TestClient(app)

DEACTIVATED_VESSEL = 4      # 赣江顺达04号，已撤回登记
QUALIFIED_VESSEL = 5        # 皖江通达05号，同港已核验
UNSHIPPED_RESERVATION = "FRSV-0001"
ARRIVED_RESERVATION = "FRSV-0002"
ARRIVED_OUTBOUND = "FOUT-0001"


@pytest.fixture(autouse=True)
def reset_store() -> None:
    for module, rows in SEED_ROWS.items():
        store._tables[module] = copy.deepcopy(rows)


def _get(path: str) -> dict:
    response = client.get(path)
    assert response.status_code == 200, response.text
    return response.json()


def _post(path: str, payload: dict | None = None) -> dict:
    response = client.post(path, json=payload or {})
    assert response.status_code == 200, response.text
    return response.json()


def _action(module: str, entry_id: int, action: str, values: dict | None = None) -> dict:
    return _post(f"/api/{module}/{entry_id}/actions",
                 {"action": action, "values": values or {}})


# ── 1. 补给站能看到哪些油没出库、哪些已到岸待签 ──────────────────────

def test_pending_workbench_shows_unshipped_and_arrived():
    payload = _get("/api/fuel/pending")
    summary = payload["summary"]
    assert summary["deactivated_vessel_count"] == 1
    assert summary["unshipped_count"] == 1
    assert summary["arrived_pending_count"] == 1

    card = payload["deactivated_vessels"][0]
    assert card["vessel_id"] == DEACTIVATED_VESSEL
    assert card["eligible"] is False
    assert card["unshipped_by_grade"] == [
        {"grade": "0号柴油", "quantity": 120, "reservation_count": 1}
    ]
    assert card["arrived_by_grade"] == [
        {"grade": "0号柴油", "quantity": 120, "outbound_count": 1}
    ]

    detail = _get(f"/api/fuel/vessel/{DEACTIVATED_VESSEL}/pending")
    assert detail["unshipped"][0]["reservation_no"] == UNSHIPPED_RESERVATION
    assert detail["unshipped"][0]["outbound_status"] == "未出库"
    assert detail["arrived_pending"][0]["outbound_no"] == ARRIVED_OUTBOUND
    assert detail["arrived_pending"][0]["status"] == "已到岸待签"


# ── 2. 预约复核：原船停用，改配同港合格船 ────────────────────────────

def test_review_reassigns_reservation_to_qualified_vessel():
    result = _post(f"/api/fuel/reservation/{UNSHIPPED_RESERVATION}/review")
    assert result["ok"], result["message"]
    details = result["details"]
    assert details["original_vessel_eligible"] is False
    assert details["reassigned"] is True
    assert details["receiving_vessel_id"] == QUALIFIED_VESSEL
    assert result["entry"]["status"] == "已改配"
    assert result["entry"]["receiving_vessel_id"] == QUALIFIED_VESSEL
    assert result["entry"]["outbound_status"] == "未出库"


def test_review_without_qualified_candidate_is_retryable():
    # 把同港合格船也停用，保留单应退回待复核而不是被作废。
    store.find("vessel", QUALIFIED_VESSEL)["status"] = "已撤回"
    result = _post(f"/api/fuel/reservation/{UNSHIPPED_RESERVATION}/review")
    assert not result["ok"]
    assert result["message"].startswith("保留单")
    reservation = store.find("fuel_reservation", 1)
    assert reservation["status"] == "待复核"

    # 恢复合格船后可以按原单重试。
    store.find("vessel", QUALIFIED_VESSEL)["status"] = "已确认"
    retry = _post(f"/api/fuel/reservation/{UNSHIPPED_RESERVATION}/review")
    assert retry["ok"], retry["message"]
    assert retry["entry"]["receiving_vessel_id"] == QUALIFIED_VESSEL


# ── 3. 交付时段冲突：同港另一艘船正等同一车油 ────────────────────────

def test_review_rejects_delivery_window_conflict_and_allows_retry():
    conflict = _post(
        f"/api/fuel/reservation/{ARRIVED_RESERVATION}/review",
        {"delivery_window": "2026-11-29 09:30-10:00"},
    )
    assert not conflict["ok"]
    assert conflict["details"]["reason"] == "delivery_window_conflict"
    assert conflict["details"]["conflicts"][0]["reservation_no"] == "FRSV-0003"
    assert conflict["details"]["conflicts"][0]["vessel_id"] == QUALIFIED_VESSEL
    assert store.find("fuel_reservation", 2)["status"] == "时段冲突"

    retry = _post(
        f"/api/fuel/reservation/{ARRIVED_RESERVATION}/review",
        {"delivery_window": "2026-11-29 11:00-12:00"},
    )
    assert retry["ok"], retry["message"]
    assert retry["entry"]["status"] == "已改配"


# ── 4. 到岸交接：材料不齐可原单重试，到岸量按出库单追溯 ──────────────

def test_arrival_handover_retries_on_same_outbound_and_traces_batch():
    failed = _post(
        f"/api/fuel/outbound/{ARRIVED_OUTBOUND}/handover",
        {"materials": []},
    )
    assert not failed["ok"]
    assert failed["message"].startswith("签收材料未齐")
    assert failed["details"]["retryable"] is True
    assert failed["details"]["outbound_no"] == ARRIVED_OUTBOUND
    assert set(failed["details"]["missing_materials"]) == {"出库单", "签收单"}

    outbound = store.find("fuel_outbound", 1)
    assert outbound["status"] == "已到岸待签"      # 失败不推进状态
    assert outbound["签收失败次数"] == 2           # 种子数据已有 1 次失败

    retry = _post(
        f"/api/fuel/outbound/{ARRIVED_OUTBOUND}/handover",
        {"materials": ["出库单", "签收单"]},
    )
    assert retry["ok"], retry["message"]
    details = retry["details"]
    assert details["assigned_vessel_id"] == QUALIFIED_VESSEL
    assert details["quantity"] == 120
    assert details["batch"] == "BATCH-20261129-A"
    assert details["outbound_no"] == ARRIVED_OUTBOUND

    trace = _get(f"/api/fuel/outbound/{ARRIVED_OUTBOUND}/trace")
    assert trace["grade"] == "0号柴油"
    assert trace["outbound_quantity"] == 120
    assert trace["arrived_quantity"] == 120
    assert trace["batch"] == "BATCH-20261129-A"
    assert trace["original_vessel_id"] == DEACTIVATED_VESSEL
    assert trace["assigned_vessel_id"] == QUALIFIED_VESSEL
    assert trace["assigned_vessel_name"] == "皖江通达05号"
    assert trace["chain"][-1] == {"step": "实际核给船舶", "value": "皖江通达05号"}


# ── 5. 一个出库号码不能同时核给原船和接油船 ──────────────────────────

def test_one_outbound_number_cannot_be_allocated_to_two_vessels():
    signed = _post(
        f"/api/fuel/outbound/{ARRIVED_OUTBOUND}/handover",
        {"materials": ["出库单", "签收单"]},
    )
    assert signed["ok"], signed["message"]
    assert store.find("fuel_outbound", 1)["实际核给"] == QUALIFIED_VESSEL

    again = _post(
        f"/api/fuel/outbound/{ARRIVED_OUTBOUND}/handover",
        {"materials": ["出库单", "签收单"], "receiving_vessel_id": DEACTIVATED_VESSEL},
    )
    assert not again["ok"]
    assert "不能同时核给" in again["message"]

    assign = _post(f"/api/fuel/outbound/{ARRIVED_OUTBOUND}/assign",
                   {"vessel_id": DEACTIVATED_VESSEL})
    assert not assign["ok"]
    assert assign["details"]["reason"] == "receiving_vessel_ineligible"


# ── 6. 停用期间不能为该船确认一笔新的补给 ────────────────────────────

def test_deactivated_vessel_cannot_confirm_new_supply():
    result = _action("fuel_supply", 4, "登记加油")
    assert not result["ok"]
    assert "停用期间不能为该船确认新的补给" in result["message"]
    assert store.find("fuel_supply", 4)["status"] == "草稿"


# ── 7. 没有有效预约时说明原因 ────────────────────────────────────────

def test_registration_without_reservation_explains_reason():
    no_reference = _action("fuel_supply", 3, "登记加油", {"vessel_id": QUALIFIED_VESSEL})
    assert not no_reference["ok"]
    assert "没有有效预约" in no_reference["message"]
    assert "保留单" in no_reference["message"]

    unreviewed = _action(
        "fuel_supply", 3, "登记加油",
        {"vessel_id": QUALIFIED_VESSEL, "保留单号": UNSHIPPED_RESERVATION},
    )
    assert not unreviewed["ok"]
    assert "尚未完成预约复核" in unreviewed["message"]

    missing = _action(
        "fuel_supply", 3, "登记加油",
        {"vessel_id": QUALIFIED_VESSEL, "保留单号": "FRSV-9999"},
    )
    assert not missing["ok"]
    assert "不存在" in missing["message"]


# ── 8. 登记加油关联保留单并校验实际取用对象 ──────────────────────────

def test_registration_links_reservation_and_validates_actual_taker():
    _post(f"/api/fuel/reservation/{UNSHIPPED_RESERVATION}/review")
    _post(f"/api/fuel/reservation/{UNSHIPPED_RESERVATION}/handover", {"operator": "值班员"})

    mismatch = _action(
        "fuel_supply", 3, "登记加油",
        {"vessel_id": DEACTIVATED_VESSEL, "保留单号": UNSHIPPED_RESERVATION, "加油数量": 120},
    )
    assert not mismatch["ok"]
    assert "停用" in mismatch["message"]

    other_vessel = _action(
        "fuel_supply", 3, "登记加油",
        {"vessel_id": 2, "保留单号": UNSHIPPED_RESERVATION, "加油数量": 120},
    )
    assert not other_vessel["ok"]
    assert "不一致" in other_vessel["message"]

    ok = _action(
        "fuel_supply", 3, "登记加油",
        {"vessel_id": QUALIFIED_VESSEL, "保留单号": UNSHIPPED_RESERVATION, "加油数量": 120},
    )
    assert ok["ok"], ok["message"]
    entry = store.find("fuel_supply", 3)
    assert entry["status"] == "已确认"
    assert entry["保留单号"] == UNSHIPPED_RESERVATION
    assert entry["vessel_id"] == QUALIFIED_VESSEL
    assert entry["receiving_vessel_id"] == QUALIFIED_VESSEL
    assert store.find("fuel_reservation", 1)["已登记数量"] == 120


# ── 9. 保留单必须先复核才能交接 ──────────────────────────────────────

def test_reservation_handover_requires_review_first():
    too_early = _post(f"/api/fuel/reservation/{UNSHIPPED_RESERVATION}/handover")
    assert not too_early["ok"]
    assert "需先完成预约复核" in too_early["message"]

    _post(f"/api/fuel/reservation/{UNSHIPPED_RESERVATION}/review")
    handed = _post(f"/api/fuel/reservation/{UNSHIPPED_RESERVATION}/handover",
                   {"operator": "九江补给站"})
    assert handed["ok"], handed["message"]
    assert handed["entry"]["status"] == "已交接"
    assert handed["entry"]["receiving_vessel_name"] == "皖江通达05号"


# ── 10. 凭据/接口也走同一套校验 ──────────────────────────────────────

def test_resource_action_endpoint_reports_domain_rejection():
    rejected = _action("fuel_reservation", 2, "复核预约",
                       {"delivery_window": "2026-11-29 09:30-10:00"})
    assert not rejected["ok"]
    assert rejected["details"]["reason"] == "delivery_window_conflict"

    accepted = _action("fuel_reservation", 1, "复核预约")
    assert accepted["ok"], accepted["message"]
    assert accepted["entry"]["status"] == "已改配"

    arrival_fail = _action("fuel_outbound", 1, "到岸交接", {"materials": []})
    assert not arrival_fail["ok"]
    assert arrival_fail["details"]["retryable"] is True

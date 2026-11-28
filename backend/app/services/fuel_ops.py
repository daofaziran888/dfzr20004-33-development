"""燃油补给处置：停用船舶的补给待核、到岸交接、改配与登记校验。

船舶撤回登记（停用）后，补给站往往还压着两类油：

1. 已经预约、但还没有装车出库的保留单；
2. 油车已经把油运到码头、签收材料未齐的到岸待签单。

本模块把这些遗留状态的判断集中在一起：

- 停用期间不能为该船确认一笔新的补给；
- 一个出库单号只能核给一条船，不能同时记给原船和接油船；
- 到岸数量按出库单追溯到油品、出库量和运输批次；
- 登记加油必须关联补给保留单，并校验实际取用对象。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.store import store

# 船舶撤回登记后按“停用”处理；兼容历史数据里可能出现的几种写法。
DEACTIVATED_VESSEL_STATUSES = {"已撤回", "已停用", "停用", "撤回"}
QUALIFIED_VESSEL_STATUS = "已确认"

OPEN_RESERVATION_STATUSES = {"待复核", "已复核", "已交接", "已改配", "时段冲突", "复核驳回"}
USABLE_RESERVATION_STATUSES = {"已复核", "已交接", "已改配"}
# 只有明确作废的保留单才关闭；时段冲突、无可用船等可改约后重试。
CLOSED_RESERVATION_STATUSES = {"已失效", "已取消", "作废"}
ARRIVED_OUTBOUND_STATUS = "已到岸待签"
SIGNED_OUTBOUND_STATUS = "已签收"
UNSHIPPED_OUTBOUND_STATUSES = {"未出库", "待出库", "待装车"}
IN_TRANSIT_OUTBOUND_STATUSES = {"已装车", "在途"}

RESERVATION_NO_FIELDS = ["保留单号", "登记编号"]
OUTBOUND_NO_FIELDS = ["出库单号", "登记编号"]


# ── 通用小工具 ────────────────────────────────────────────────────────

def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today_text() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def as_number(value: Any, default: float = 0.0) -> float:
    """把“120”“120升”“120 L”等写法统一转成数字。"""
    if value is None or value == "":
        return default
    if isinstance(value, (int, float)):
        return float(value)
    text = (
        str(value).strip().lower()
        .replace("升", "")
        .replace("l", "")
        .replace("吨", "")
        .replace("t", "")
        .replace(",", "")
        .replace(" ", "")
    )
    try:
        return float(text)
    except (TypeError, ValueError):
        return default


def clean_number(value: Any) -> int | float:
    number = as_number(value)
    return int(number) if number.is_integer() else number


def as_id(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _find_by_no(module: str, fields: list[str], value: Any) -> dict[str, Any] | None:
    """按 id 或业务单号找记录：先按 id，再按单号字符串。"""
    if value is None or value == "":
        return None
    numeric = as_id(value)
    if numeric is not None:
        entry = store.find(module, numeric)
        if entry is not None:
            return entry
    text = str(value).strip()
    for row in store.rows(module):
        if any(str(row.get(field, "")).strip() == text for field in fields):
            return row
    return None


def find_reservation(value: Any) -> dict[str, Any] | None:
    return _find_by_no("fuel_reservation", RESERVATION_NO_FIELDS, value)


def find_outbound(value: Any) -> dict[str, Any] | None:
    return _find_by_no("fuel_outbound", OUTBOUND_NO_FIELDS, value)


def vessel_name(vessel_id: Any) -> str:
    vessel = store.find("vessel", as_id(vessel_id) or 0)
    return str(vessel.get("船名", f"船舶{vessel_id}")) if vessel else f"船舶{vessel_id}"


def reservation_no(reservation: dict[str, Any]) -> str:
    return str(reservation.get("保留单号") or reservation.get("登记编号") or reservation.get("id"))


def outbound_no(outbound: dict[str, Any]) -> str:
    return str(outbound.get("出库单号") or outbound.get("登记编号") or outbound.get("id"))


# ── 船舶使用资格 ──────────────────────────────────────────────────────

def is_vessel_deactivated(vessel_id: Any) -> bool:
    vessel = store.find("vessel", as_id(vessel_id) or 0)
    if vessel is None:
        return True
    return str(vessel.get("status", "")) in DEACTIVATED_VESSEL_STATUSES


def _reservations_for_vessel(vessel_id: Any) -> list[dict[str, Any]]:
    numeric = as_id(vessel_id)
    return [
        row for row in store.rows("fuel_reservation")
        if as_id(row.get("vessel_id")) == numeric
        or as_id(row.get("receiving_vessel_id")) == numeric
    ]


def _outbound_for_vessel(vessel_id: Any) -> list[dict[str, Any]]:
    numeric = as_id(vessel_id)
    return [
        row for row in store.rows("fuel_outbound")
        if as_id(row.get("vessel_id")) == numeric
        or as_id(row.get("实际核给")) == numeric
    ]


def vessel_supply_eligibility(vessel_id: Any) -> dict[str, Any]:
    """核验一条船现在还能不能取用补给，并列出未了结的补给。"""
    numeric = as_id(vessel_id)
    vessel = store.find("vessel", numeric or 0)
    if vessel is None:
        return {
            "found": False,
            "vessel_id": numeric,
            "eligible": False,
            "reason": "船舶不存在或已归档",
            "reasons": ["船舶不存在或已归档"],
            "open_reservations": [],
            "arrived_outbound": [],
        }

    status = str(vessel.get("status", ""))
    reasons: list[str] = []
    if status in DEACTIVATED_VESSEL_STATUSES:
        reasons.append(f"船舶状态为{status}（已撤回登记/停用），不能作为新的取用对象")
    elif status != QUALIFIED_VESSEL_STATUS:
        reasons.append(f"船舶状态为{status}，尚未完成核验")

    open_reservations = [
        row for row in _reservations_for_vessel(numeric)
        if str(row.get("status")) not in CLOSED_RESERVATION_STATUSES
        and str(row.get("status")) != "已签收"
    ]
    arrived_outbound = [
        row for row in _outbound_for_vessel(numeric)
        if str(row.get("status")) == ARRIVED_OUTBOUND_STATUS
    ]

    return {
        "found": True,
        "vessel_id": numeric,
        "vessel_name": vessel.get("船名", "—"),
        "status": status,
        "eligible": not reasons,
        "reason": "；".join(reasons) if reasons else "可以正常取用补给",
        "reasons": reasons,
        "open_reservations": [_reservation_view(row) for row in open_reservations],
        "arrived_outbound": [_outbound_view(row) for row in arrived_outbound],
    }


# ── 视图与统计 ────────────────────────────────────────────────────────

def _reservation_view(row: dict[str, Any]) -> dict[str, Any]:
    receiver = as_id(row.get("receiving_vessel_id"))
    return {
        "id": row.get("id"),
        "reservation_no": reservation_no(row),
        "status": row.get("status"),
        "vessel_id": as_id(row.get("vessel_id")),
        "vessel_name": vessel_name(row.get("vessel_id")),
        "receiving_vessel_id": receiver,
        "receiving_vessel_name": vessel_name(receiver) if receiver else None,
        "grade": row.get("油品标号"),
        "quantity": clean_number(row.get("预约数量")),
        "port": row.get("补给港口"),
        "delivery_window": row.get("预约时段"),
        "outbound_status": row.get("出库状态", "未出库"),
        "outbound_no": row.get("出库单号"),
        "handed_over_at": row.get("交接时间"),
        "review_note": row.get("复核结论"),
    }


def _outbound_view(row: dict[str, Any]) -> dict[str, Any]:
    receiver = as_id(row.get("实际核给"))
    return {
        "id": row.get("id"),
        "outbound_no": outbound_no(row),
        "status": row.get("status"),
        "reservation_id": as_id(row.get("reservation_id")),
        "reservation_no": row.get("保留单号"),
        "vessel_id": as_id(row.get("vessel_id")),
        "vessel_name": vessel_name(row.get("vessel_id")),
        "assigned_vessel_id": receiver,
        "assigned_vessel_name": vessel_name(receiver) if receiver else None,
        "grade": row.get("油品标号"),
        "quantity": clean_number(row.get("出库量")),
        "batch": row.get("运输批次"),
        "port": row.get("补给港口"),
        "arrived_at": row.get("到岸时间"),
        "signed_at": row.get("签收时间"),
        "sign_retry_count": int(row.get("签收失败次数") or 0),
        "last_failure": row.get("最近失败原因"),
    }


def supply_pending_workbench() -> dict[str, Any]:
    """停用船舶的补给待核：哪些油品还没出库、哪些已到岸待签、哪些保留单待交接。"""
    vessel_ids: list[int] = []
    for row in store.rows("fuel_reservation"):
        vid = as_id(row.get("vessel_id"))
        if vid is not None and is_vessel_deactivated(vid):
            vessel_ids.append(vid)
    for row in store.rows("fuel_outbound"):
        vid = as_id(row.get("vessel_id"))
        if vid is not None and is_vessel_deactivated(vid):
            vessel_ids.append(vid)
    for row in store.rows("vessel"):
        if str(row.get("status", "")) in DEACTIVATED_VESSEL_STATUSES:
            vessel_ids.append(as_id(row.get("id")))

    cards: list[dict[str, Any]] = []
    for vid in sorted({v for v in vessel_ids if v is not None}):
        reservations = [
            row for row in store.rows("fuel_reservation")
            if as_id(row.get("vessel_id")) == vid
            and str(row.get("status")) not in CLOSED_RESERVATION_STATUSES
        ]
        outbounds = [
            row for row in store.rows("fuel_outbound")
            if (as_id(row.get("vessel_id")) == vid
                or as_id(row.get("实际核给")) == vid)
            and str(row.get("status")) not in {SIGNED_OUTBOUND_STATUS, "已失效"}
        ]
        unshipped = [
            row for row in reservations
            if str(row.get("出库状态", "未出库")) in UNSHIPPED_OUTBOUND_STATUSES
        ]
        arrived = [
            row for row in outbounds
            if str(row.get("status")) == ARRIVED_OUTBOUND_STATUS
        ]
        handover_pending = [
            row for row in reservations
            if str(row.get("status")) in {"已复核", "已改配"}
        ]
        unshipped_by_grade: dict[str, dict[str, Any]] = {}
        for row in unshipped:
            grade = str(row.get("油品标号", "—"))
            bucket = unshipped_by_grade.setdefault(
                grade, {"grade": grade, "quantity": 0.0, "reservation_count": 0})
            bucket["quantity"] += as_number(row.get("预约数量"))
            bucket["reservation_count"] += 1
        arrived_by_grade: dict[str, dict[str, Any]] = {}
        for row in arrived:
            grade = str(row.get("油品标号", "—"))
            bucket = arrived_by_grade.setdefault(
                grade, {"grade": grade, "quantity": 0.0, "outbound_count": 0})
            bucket["quantity"] += as_number(row.get("出库量"))
            bucket["outbound_count"] += 1

        cards.append({
            "vessel_id": vid,
            "vessel_name": vessel_name(vid),
            "vessel_status": (store.find("vessel", vid) or {}).get("status", "—"),
            "eligible": not is_vessel_deactivated(vid),
            "unshipped": [_reservation_view(row) for row in unshipped],
            "unshipped_by_grade": [
                {**bucket, "quantity": clean_number(bucket["quantity"])}
                for bucket in unshipped_by_grade.values()
            ],
            "arrived_pending": [_outbound_view(row) for row in arrived],
            "arrived_by_grade": [
                {**bucket, "quantity": clean_number(bucket["quantity"])}
                for bucket in arrived_by_grade.values()
            ],
            "handover_pending": [_reservation_view(row) for row in handover_pending],
            "reservations": [_reservation_view(row) for row in reservations],
            "outbounds": [_outbound_view(row) for row in outbounds],
        })

    return {
        "deactivated_vessels": cards,
        "summary": {
            "deactivated_vessel_count": len(cards),
            "unshipped_count": sum(len(card["unshipped"]) for card in cards),
            "arrived_pending_count": sum(len(card["arrived_pending"]) for card in cards),
            "handover_pending_count": sum(len(card["handover_pending"]) for card in cards),
        },
    }


def deactivated_vessel_supplies(vessel_id: Any) -> dict[str, Any]:
    numeric = as_id(vessel_id)
    workbench = supply_pending_workbench()
    for card in workbench["deactivated_vessels"]:
        if card["vessel_id"] == numeric:
            return {"found": True, **card}
    if store.find("vessel", numeric or 0) is None:
        return {"found": False, "vessel_id": numeric, "reason": "船舶不存在或已归档"}
    return {
        "found": True,
        "vessel_id": numeric,
        "vessel_name": vessel_name(numeric),
        "eligible": not is_vessel_deactivated(numeric),
        "unshipped": [],
        "unshipped_by_grade": [],
        "arrived_pending": [],
        "arrived_by_grade": [],
        "handover_pending": [],
        "reservations": [],
        "outbounds": [],
    }


# ── 预约时段与冲突 ────────────────────────────────────────────────────

def _parse_window(value: Any) -> tuple[str, int, int] | None:
    """解析“2026-11-28 09:00-10:00”或“09:00-10:00”，返回(日期, 起始分钟, 结束分钟)。"""
    if not value:
        return None
    text = str(value).strip().replace("～", "-").replace("~", "-").replace("—", "-")
    date = ""
    time_part = text
    if " " in text:
        pieces = text.split()
        if len(pieces) >= 2:
            date, time_part = pieces[0], pieces[-1]
    if "-" not in time_part:
        return None
    start_text, end_text = time_part.split("-", 1)

    def minutes(chunk: str) -> int | None:
        chunk = chunk.strip()
        if ":" not in chunk:
            return None
        hour_text, minute_text = chunk.split(":", 1)
        try:
            return int(hour_text) * 60 + int(minute_text)
        except ValueError:
            return None

    start, end = minutes(start_text), minutes(end_text)
    if start is None or end is None:
        return None
    if end <= start:
        end += 24 * 60
    return date or "", start, end


def _delivery_conflicts_at(
    reservation: dict[str, Any],
    receiving_vessel_id: int | None,
    window: Any,
    *,
    ignore: tuple[dict[str, Any], ...] = (),
) -> list[dict[str, Any]]:
    """同港接油船在给定时段内是否与其它预约撞车（可忽略正在办理的单）。"""
    conflicts: list[dict[str, Any]] = []
    if receiving_vessel_id is None or not window:
        return conflicts
    port = reservation.get("补给港口")
    for row in store.rows("fuel_reservation"):
        if row in ignore or row is reservation:
            continue
        if str(row.get("status")) in CLOSED_RESERVATION_STATUSES:
            continue
        same_receiver = (
            as_id(row.get("receiving_vessel_id")) == receiving_vessel_id
            or as_id(row.get("vessel_id")) == receiving_vessel_id
        )
        if not same_receiver:
            continue
        if port and row.get("补给港口") and row.get("补给港口") != port:
            continue
        if _windows_overlap(window, row.get("预约时段")):
            conflicts.append({
                "reservation_no": reservation_no(row),
                "delivery_window": row.get("预约时段"),
                "vessel_id": receiving_vessel_id,
                "vessel_name": vessel_name(receiving_vessel_id),
                "reason": f"接油船{vessel_name(receiving_vessel_id)}在同一时段已有预约 {reservation_no(row)}",
            })
    return conflicts


def _windows_overlap(left: Any, right: Any) -> bool:
    first, second = _parse_window(left), _parse_window(right)
    if first is None or second is None:
        return False
    if first[0] and second[0] and first[0] != second[0]:
        return False
    return first[1] < second[2] and second[1] < first[2]


def delivery_conflicts(
    reservation: dict[str, Any],
    receiving_vessel_id: int | None,
    window: Any,
) -> list[dict[str, Any]]:
    """同一接油船在同港的其它预约如果时段重叠，返回冲突明细。"""
    conflicts: list[dict[str, Any]] = []
    if receiving_vessel_id is None or not window:
        return conflicts
    port = reservation.get("补给港口")
    for row in store.rows("fuel_reservation"):
        if row is reservation:
            continue
        if str(row.get("status")) in CLOSED_RESERVATION_STATUSES:
            continue
        same_receiver = (
            as_id(row.get("receiving_vessel_id")) == receiving_vessel_id
            or as_id(row.get("vessel_id")) == receiving_vessel_id
        )
        if not same_receiver:
            continue
        if port and row.get("补给港口") and row.get("补给港口") != port:
            continue
        if _windows_overlap(window, row.get("预约时段")):
            conflicts.append({
                "reservation_no": reservation_no(row),
                "delivery_window": row.get("预约时段"),
                "vessel_id": receiving_vessel_id,
                "vessel_name": vessel_name(receiving_vessel_id),
                "reason": f"接油船{vessel_name(receiving_vessel_id)}在同一时段已有预约 {reservation_no(row)}",
            })
    return conflicts


# ── 候选取用船 ────────────────────────────────────────────────────────

def _qualified_same_port_candidates(reservation: dict[str, Any]) -> list[dict[str, Any]]:
    """同港、已核验、未停用的候选接油船，优先正在等同批油车的船。"""
    port = str(reservation.get("补给港口") or "")
    original = as_id(reservation.get("vessel_id"))
    batch = None
    for outbound in store.rows("fuel_outbound"):
        if as_id(outbound.get("reservation_id")) == as_id(reservation.get("id")):
            batch = outbound.get("运输批次")
            break

    scored: list[tuple[int, int, dict[str, Any]]] = []
    for vessel in store.rows("vessel"):
        vid = as_id(vessel.get("id"))
        if vid is None or vid == original:
            continue
        if str(vessel.get("status", "")) in DEACTIVATED_VESSEL_STATUSES:
            continue
        if str(vessel.get("status", "")) != QUALIFIED_VESSEL_STATUS:
            continue
        same_port = False
        same_batch = False
        for row in store.rows("fuel_reservation"):
            if (as_id(row.get("vessel_id")) == vid
                    or as_id(row.get("receiving_vessel_id")) == vid):
                if port and row.get("补给港口") == port:
                    same_port = True
        for row in store.rows("fuel_outbound"):
            if as_id(row.get("vessel_id")) == vid or as_id(row.get("实际核给")) == vid:
                if port and row.get("补给港口") == port:
                    same_port = True
                if batch and row.get("运输批次") == batch:
                    same_batch = True
        if not same_port:
            continue
        score = (2 if same_batch else 0) + 1
        scored.append((score, vid, vessel))

    scored.sort(key=lambda item: (-item[0], item[1]))
    return [vessel for _, _, vessel in scored]


def choose_receiving_vessel(reservation: dict[str, Any]) -> dict[str, Any] | None:
    candidates = _qualified_same_port_candidates(reservation)
    return candidates[0] if candidates else None


# ── 预约复核 ──────────────────────────────────────────────────────────

def _result(ok: bool, message: str, *, reason: str | None = None, **data: Any) -> dict[str, Any]:
    payload = {"ok": ok, "message": message}
    if reason:
        payload["reason"] = reason
    payload.update(data)
    return payload


def review_reservation(reservation_ref: Any, values: dict[str, Any] | None = None) -> dict[str, Any]:
    """复核停用船舶的补给预约：原船不能取用时改配给同港合格船。"""
    values = values or {}
    reservation = find_reservation(reservation_ref)
    if reservation is None:
        return _result(False, f"补给保留单 {reservation_ref} 不存在", reason="reservation_not_found")

    status = str(reservation.get("status"))
    if status in CLOSED_RESERVATION_STATUSES:
        return _result(
            False,
            f"保留单 {reservation_no(reservation)} 已经{status}，没有可复核的预约",
            reason="reservation_closed",
            reservation=_reservation_view(reservation),
        )
    if status in {"已交接", "已签收"}:
        return _result(
            True,
            f"保留单 {reservation_no(reservation)} 已经{status}，无需重复复核",
            reason="already_handed_over",
            reservation=_reservation_view(reservation),
        )
    if status in {"已复核", "已改配"} and not (
            values.get("delivery_window") or values.get("receiving_vessel_id")):
        return _result(
            True,
            f"保留单 {reservation_no(reservation)} 已经复核，无需重复办理",
            reason="already_reviewed",
            reservation=_reservation_view(reservation),
        )

    original_id = as_id(reservation.get("vessel_id"))
    original_check = vessel_supply_eligibility(original_id)
    original_eligible = bool(original_check["eligible"])

    window = values.get("delivery_window") or values.get("预约时段")
    if window:
        reservation["预约时段"] = window

    explicit_receiver = as_id(values.get("receiving_vessel_id"))
    receiver_id = explicit_receiver
    candidate: dict[str, Any] | None = None
    if receiver_id is None:
        if original_eligible:
            receiver_id = original_id
        else:
            candidate = choose_receiving_vessel(reservation)
            receiver_id = as_id(candidate.get("id")) if candidate else None
    elif not original_eligible:
        candidate = store.find("vessel", receiver_id)

    if receiver_id is None:
        reservation["status"] = "待复核"
        reservation["pending"] = True
        reservation["abnormal"] = True
        reservation["复核时间"] = now_text()
        reservation["复核结论"] = "原船已停用，且同港没有可接收的合格船舶"
        return _result(
            False,
            f"保留单 {reservation_no(reservation)} 无法复核：原船{vessel_name(original_id)}已停用，同港没有可接收的合格船舶",
            reason="no_qualified_vessel",
            reservation=_reservation_view(reservation),
            original_vessel_eligible=False,
        )

    receiver_check = vessel_supply_eligibility(receiver_id)
    if not receiver_check["eligible"]:
        reservation["status"] = "复核驳回"
        reservation["pending"] = True
        reservation["abnormal"] = True
        reservation["复核时间"] = now_text()
        reservation["复核结论"] = f"接油船{vessel_name(receiver_id)}不具备取用资格"
        return _result(
            False,
            f"接油船{vessel_name(receiver_id)}不具备取用资格：{receiver_check['reason']}",
            reason="receiving_vessel_ineligible",
            reservation=_reservation_view(reservation),
            receiving_vessel_eligibility=receiver_check,
        )

    conflicts = delivery_conflicts(reservation, receiver_id, reservation.get("预约时段"))
    if conflicts and not values.get("override_conflict"):
        reservation["status"] = "时段冲突"
        reservation["pending"] = True
        reservation["abnormal"] = True
        reservation["复核时间"] = now_text()
        reservation["复核结论"] = "接油船交付时段冲突，需改约时段后再复核"
        return _result(
            False,
            f"接油船{vessel_name(receiver_id)}交付时段冲突：{conflicts[0]['reason']}，请改约时段或确认覆盖后重试",
            reason="delivery_window_conflict",
            reservation=_reservation_view(reservation),
            conflicts=conflicts,
            receiving_vessel_id=receiver_id,
        )

    outbound = _outbound_for_reservation(reservation)
    if outbound is not None:
        assigned = as_id(outbound.get("实际核给"))
        if assigned is not None and assigned != receiver_id:
            return _result(
                False,
                f"出库单号 {outbound_no(outbound)} 已经核给{vessel_name(assigned)}，不能同时核给{vessel_name(receiver_id)}",
                reason="outbound_already_allocated",
                outbound=_outbound_view(outbound),
            )

    reassigned = receiver_id != original_id
    reservation["receiving_vessel_id"] = receiver_id
    reservation["交接对象"] = vessel_name(receiver_id)
    reservation["复核时间"] = now_text()
    reservation["status"] = "已改配" if reassigned else "已复核"
    reservation["pending"] = False
    reservation["abnormal"] = False
    if reassigned:
        reservation["复核结论"] = f"原船{vessel_name(original_id)}已停用，改配给同港合格船{vessel_name(receiver_id)}"
        # 出库单只有一张票据，原船停用后必须整体改核给接油船，不能两边都记。
        if outbound is not None:
            outbound["实际核给"] = receiver_id
            outbound["接收船"] = vessel_name(receiver_id)
            outbound["改配时间"] = now_text()
            if str(outbound.get("status")) == "未出库":
                outbound["status"] = "已装车"
    else:
        reservation["复核结论"] = "原船资格有效，按原预约取用"

    return _result(
        True,
        reservation["复核结论"],
        reservation=_reservation_view(reservation),
        original_vessel_eligible=original_eligible,
        original_vessel_id=original_id,
        receiving_vessel_id=receiver_id,
        receiving_vessel_name=vessel_name(receiver_id),
        reassigned=reassigned,
        outbound=_outbound_view(outbound) if outbound else None,
    )


def _outbound_for_reservation(reservation: dict[str, Any]) -> dict[str, Any] | None:
    outbound_no_value = reservation.get("出库单号")
    if outbound_no_value:
        found = find_outbound(outbound_no_value)
        if found is not None:
            return found
    for row in store.rows("fuel_outbound"):
        if as_id(row.get("reservation_id")) == as_id(reservation.get("id")):
            return row
    return None


# ── 交接补给保留单 ────────────────────────────────────────────────────

def handover_reservation(reservation_ref: Any, values: dict[str, Any] | None = None) -> dict[str, Any]:
    """把保留单交接给实际取用船；原船停用时必须交接给已改配的接油船。"""
    values = values or {}
    reservation = find_reservation(reservation_ref)
    if reservation is None:
        return _result(False, f"补给保留单 {reservation_ref} 不存在", reason="reservation_not_found")

    status = str(reservation.get("status"))
    if status == "已交接":
        return _result(
            True,
            f"保留单 {reservation_no(reservation)} 已经交接，无需重复办理",
            reason="already_handed_over",
            reservation=_reservation_view(reservation),
        )
    if status not in {"已复核", "已改配"}:
        return _result(
            False,
            f"保留单 {reservation_no(reservation)} 当前为{status}，需先完成预约复核",
            reason="reservation_not_reviewed",
            reservation=_reservation_view(reservation),
        )

    receiver_id = as_id(values.get("receiving_vessel_id")) or as_id(
        reservation.get("receiving_vessel_id"))
    if receiver_id is None:
        receiver_id = as_id(reservation.get("vessel_id"))
    if is_vessel_deactivated(receiver_id):
        return _result(
            False,
            f"船舶{vessel_name(receiver_id)}已停用，不能接收保留单",
            reason="vessel_deactivated",
        )

    outbound = _outbound_for_reservation(reservation)
    if outbound is not None:
        assigned = as_id(outbound.get("实际核给"))
        if assigned is not None and assigned != receiver_id:
            return _result(
                False,
                f"出库单号 {outbound_no(outbound)} 已核给{vessel_name(assigned)}，不能同时交接给{vessel_name(receiver_id)}",
                reason="outbound_already_allocated",
                outbound=_outbound_view(outbound),
            )

    reservation["receiving_vessel_id"] = receiver_id
    reservation["交接对象"] = vessel_name(receiver_id)
    reservation["交接时间"] = now_text()
    reservation["交接人"] = str(values.get("operator") or "补给站值班员")
    reservation["status"] = "已交接"
    reservation["pending"] = False
    reservation["abnormal"] = False
    reservation["交接备注"] = str(values.get("remark") or "保留单已随油车交接")
    if outbound is not None and as_id(outbound.get("实际核给")) is None:
        outbound["实际核给"] = receiver_id
        outbound["接收船"] = vessel_name(receiver_id)

    return _result(
        True,
        f"保留单 {reservation_no(reservation)} 已交接给{vessel_name(receiver_id)}",
        reservation=_reservation_view(reservation),
        outbound=_outbound_view(outbound) if outbound else None,
    )


# ── 到岸交接与签收 ────────────────────────────────────────────────────

SIGN_MATERIAL_ALIASES = {
    "出库单": ("出库单", "出库凭单", "出库号码"),
    "签收单": ("签收单", "接油船签收单", "签收凭据"),
}


def _material_list(values: dict[str, Any]) -> list[str]:
    raw = values.get("materials", values.get("签收材料", []))
    if raw is None:
        return []
    if isinstance(raw, str):
        for separator in ("、", ",", "，", ";", "；", "\n"):
            raw = raw.replace(separator, "|")
        return [item.strip() for item in raw.split("|") if item.strip()]
    if isinstance(raw, (list, tuple, set)):
        return [str(item).strip() for item in raw if str(item).strip()]
    return [str(raw).strip()]


def _missing_materials(materials: list[str]) -> list[str]:
    joined = " ".join(materials)
    return [
        name for name, aliases in SIGN_MATERIAL_ALIASES.items()
        if not any(alias in joined for alias in aliases)
    ]


def _arrival_window(values: dict[str, Any], outbound: dict[str, Any],
                    reservation: dict[str, Any] | None) -> str:
    if values.get("delivery_window"):
        return str(values["delivery_window"])
    if reservation and reservation.get("预约时段"):
        return str(reservation["预约时段"])
    arrived = str(outbound.get("到岸时间") or now_text())
    date = arrived.split(" ")[0] if " " in arrived else today_text()
    if " " in arrived:
        clock = arrived.split(" ")[1][:5]
        hour, minute = (clock.split(":") + ["0"])[:2]
        start = int(hour) * 60 + int(minute)
        end = start + 60
        return f"{date} {start // 60:02d}:{start % 60:02d}-{end // 60:02d}:{end % 60:02d}"
    return f"{date} 00:00-23:59"


def _append_event(outbound: dict[str, Any], event: str, detail: str = "") -> None:
    events = outbound.setdefault("events", [])
    if not isinstance(events, list):
        events = []
        outbound["events"] = events
    events.append({"time": now_text(), "event": event, "detail": detail})


def handover_arrival(outbound_ref: Any, values: dict[str, Any] | None = None) -> dict[str, Any]:
    """办理油车到岸交接：核对出库单、签收材料与实际取用对象。"""
    values = values or {}
    outbound = find_outbound(outbound_ref)
    if outbound is None:
        return _result(False, f"出库单 {outbound_ref} 不存在", reason="outbound_not_found")

    reference = outbound_no(outbound)
    if str(outbound.get("status")) == SIGNED_OUTBOUND_STATUS:
        signed_to = as_id(outbound.get("实际核给"))
        requested = as_id(values.get("receiving_vessel_id"))
        if requested is not None and signed_to is not None and requested != signed_to:
            return _result(
                False,
                f"出库单号 {reference} 已经签收核给{vessel_name(signed_to)}，不能同时核给{vessel_name(requested)}",
                reason="outbound_already_allocated",
                outbound=_outbound_view(outbound),
            )
        return _result(
            True,
            f"出库单 {reference} 已签收，无需重复办理",
            reason="already_signed",
            outbound=_outbound_view(outbound),
            trace=outbound_trace(reference),
        )

    if str(outbound.get("status")) not in {ARRIVED_OUTBOUND_STATUS, *IN_TRANSIT_OUTBOUND_STATUSES}:
        return _result(
            False,
            f"出库单 {reference} 当前为{outbound.get('status')}，尚未到岸，不能办理到岸交接",
            reason="outbound_not_arrived",
            outbound=_outbound_view(outbound),
        )

    materials = _material_list(values)
    missing = _missing_materials(materials)
    if missing and not values.get("materials_complete"):
        outbound["签收失败次数"] = int(outbound.get("签收失败次数") or 0) + 1
        outbound["最近失败原因"] = f"签收材料未齐：{'、'.join(missing)}"
        outbound["status"] = ARRIVED_OUTBOUND_STATUS
        outbound["pending"] = True
        outbound["abnormal"] = True
        _append_event(outbound, "签收失败", outbound["最近失败原因"])
        return _result(
            False,
            f"签收材料未齐：{'、'.join(missing)}；请补齐后以原出库单号 {reference} 重试",
            reason="materials_incomplete",
            retryable=True,
            outbound_no=reference,
            missing_materials=missing,
            sign_retry_count=outbound["签收失败次数"],
            outbound=_outbound_view(outbound),
        )

    reservation = _reservation_for_outbound(outbound)
    receiver_id = as_id(values.get("receiving_vessel_id")) or as_id(outbound.get("实际核给"))
    if receiver_id is None:
        original_id = as_id(outbound.get("vessel_id"))
        if not is_vessel_deactivated(original_id) and vessel_supply_eligibility(original_id)["eligible"]:
            receiver_id = original_id
        elif reservation is not None:
            reserved_receiver = as_id(reservation.get("receiving_vessel_id"))
            if reserved_receiver is not None and vessel_supply_eligibility(reserved_receiver)["eligible"]:
                receiver_id = reserved_receiver
            else:
                candidate = choose_receiving_vessel(reservation)
                receiver_id = as_id(candidate.get("id")) if candidate else None
    if receiver_id is None:
        return _result(
            False,
            f"出库单 {reference} 的原船已停用，且同港没有可接收的合格船舶",
            reason="no_qualified_vessel",
            outbound=_outbound_view(outbound),
        )

    receiver_check = vessel_supply_eligibility(receiver_id)
    if not receiver_check["eligible"]:
        return _result(
            False,
            f"船舶{vessel_name(receiver_id)}不具备取用资格：{receiver_check['reason']}",
            reason="receiving_vessel_ineligible",
            receiving_vessel_eligibility=receiver_check,
            outbound=_outbound_view(outbound),
        )

    window = _arrival_window(values, outbound, reservation)
    conflicts: list[dict[str, Any]] = []
    if reservation is not None:
        # 到岸交接用的是油车这一趟的实际运力时段，和保留单原预约时段不是一回事。
        probe = {**reservation, "预约时段": window}
        conflicts = [
            item for item in _delivery_conflicts_at(
                probe, receiver_id, window, ignore=(reservation, outbound))
        ]
    if conflicts and not values.get("override_conflict"):
        outbound["最近失败原因"] = f"交付时段冲突：{conflicts[0]['reason']}"
        outbound["pending"] = True
        outbound["abnormal"] = True
        _append_event(outbound, "交接冲突", outbound["最近失败原因"])
        return _result(
            False,
            f"交付时段冲突：{conflicts[0]['reason']}，请改约时段或确认覆盖后重试",
            reason="delivery_window_conflict",
            conflicts=conflicts,
            outbound=_outbound_view(outbound),
        )

    assigned = as_id(outbound.get("实际核给"))
    if assigned is not None and assigned != receiver_id:
        return _result(
            False,
            f"出库单号 {reference} 已核给{vessel_name(assigned)}，不能同时核给{vessel_name(receiver_id)}",
            reason="outbound_already_allocated",
            outbound=_outbound_view(outbound),
        )
    if reservation is not None:
        reserved_receiver = as_id(reservation.get("receiving_vessel_id"))
        if reserved_receiver is not None and reserved_receiver != receiver_id:
            return _result(
                False,
                f"保留单 {reservation_no(reservation)} 已改配给{vessel_name(reserved_receiver)}，出库单不能另核给{vessel_name(receiver_id)}",
                reason="reservation_assigned_other",
                outbound=_outbound_view(outbound),
                reservation=_reservation_view(reservation),
            )

    arrived_quantity = as_number(values.get("arrived_quantity"), as_number(outbound.get("出库量")))
    outbound_quantity = as_number(outbound.get("出库量"))
    if arrived_quantity <= 0:
        return _result(False, "到岸数量必须大于 0", reason="invalid_quantity")
    if outbound_quantity > 0 and arrived_quantity > outbound_quantity + 1e-9:
        return _result(
            False,
            f"到岸数量 {clean_number(arrived_quantity)} 超过出库量 {clean_number(outbound_quantity)}，需先核对出库单",
            reason="quantity_exceeds_outbound",
            outbound=_outbound_view(outbound),
        )

    outbound["实际核给"] = receiver_id
    outbound["接收船"] = vessel_name(receiver_id)
    outbound["到岸数量"] = clean_number(arrived_quantity)
    outbound["签收材料"] = materials
    outbound["签收时间"] = now_text()
    outbound["status"] = SIGNED_OUTBOUND_STATUS
    outbound["pending"] = False
    outbound["abnormal"] = False
    outbound["最近失败原因"] = None
    _append_event(outbound, "到岸签收", f"核给{vessel_name(receiver_id)}，{clean_number(arrived_quantity)}")

    if reservation is not None:
        previous_receiver = as_id(reservation.get("receiving_vessel_id"))
        reservation["receiving_vessel_id"] = receiver_id
        reservation["交接对象"] = vessel_name(receiver_id)
        if str(reservation.get("status")) in {"待复核", "复核驳回"}:
            reservation["status"] = "已改配" if receiver_id != as_id(reservation.get("vessel_id")) else "已复核"
        elif str(reservation.get("status")) in {"已复核", "已改配"}:
            reservation["status"] = "已交接"
        reservation["出库状态"] = SIGNED_OUTBOUND_STATUS
        reservation["交接时间"] = reservation.get("交接时间") or now_text()
        reservation["pending"] = False
        reservation["abnormal"] = False
        if previous_receiver is None and receiver_id != as_id(reservation.get("vessel_id")):
            reservation["复核结论"] = f"原船已停用，到岸油品核给{vessel_name(receiver_id)}"

    return _result(
        True,
        f"出库单 {reference} 已到岸签收，{clean_number(arrived_quantity)} 升{outbound.get('油品标号', '油品')}核给{vessel_name(receiver_id)}",
        outbound=_outbound_view(outbound),
        reservation=_reservation_view(reservation) if reservation else None,
        assigned_vessel_id=receiver_id,
        assigned_vessel_name=vessel_name(receiver_id),
        grade=outbound.get("油品标号"),
        quantity=clean_number(arrived_quantity),
        batch=outbound.get("运输批次"),
        outbound_no=reference,
        reservation_no=reservation_no(reservation) if reservation else None,
        trace=outbound_trace(reference),
    )


def _reservation_for_outbound(outbound: dict[str, Any]) -> dict[str, Any] | None:
    reservation_id = as_id(outbound.get("reservation_id"))
    if reservation_id is not None:
        found = store.find("fuel_reservation", reservation_id)
        if found is not None:
            return found
    reservation_no_value = outbound.get("保留单号")
    if reservation_no_value:
        return find_reservation(reservation_no_value)
    return None


# ── 出库追溯 ──────────────────────────────────────────────────────────

def outbound_trace(outbound_ref: Any) -> dict[str, Any]:
    """按出库单追到油品、出库量和运输批次，并给出最终记账对象。"""
    outbound = find_outbound(outbound_ref)
    if outbound is None:
        return {"found": False, "outbound_no": str(outbound_ref)}
    reservation = _reservation_for_outbound(outbound)
    receiver_id = as_id(outbound.get("实际核给"))
    return {
        "found": True,
        "outbound_no": outbound_no(outbound),
        "status": outbound.get("status"),
        "grade": outbound.get("油品标号"),
        "outbound_quantity": clean_number(outbound.get("出库量")),
        "arrived_quantity": clean_number(outbound.get("到岸数量")) if outbound.get("到岸数量") is not None else None,
        "batch": outbound.get("运输批次"),
        "port": outbound.get("补给港口"),
        "original_vessel_id": as_id(outbound.get("vessel_id")),
        "original_vessel_name": vessel_name(outbound.get("vessel_id")),
        "assigned_vessel_id": receiver_id,
        "assigned_vessel_name": vessel_name(receiver_id) if receiver_id else None,
        "reservation_no": reservation_no(reservation) if reservation else outbound.get("保留单号"),
        "reservation": _reservation_view(reservation) if reservation else None,
        "arrived_at": outbound.get("到岸时间"),
        "signed_at": outbound.get("签收时间"),
        "sign_retry_count": int(outbound.get("签收失败次数") or 0),
        "events": list(outbound.get("events") or []),
        "chain": [
            {"step": "补给保留单", "no": reservation_no(reservation) if reservation else None},
            {"step": "油品", "value": outbound.get("油品标号")},
            {"step": "出库量", "value": clean_number(outbound.get("出库量"))},
            {"step": "运输批次", "value": outbound.get("运输批次")},
            {"step": "实际核给船舶", "value": vessel_name(receiver_id) if receiver_id else None},
        ],
    }


# ── 出库单核给 ────────────────────────────────────────────────────────

def assign_outbound(outbound_ref: Any, values: dict[str, Any] | None = None) -> dict[str, Any]:
    """把一张出库单核给唯一一条船；不同船舶不能共享同一个出库号码。"""
    values = values or {}
    outbound = find_outbound(outbound_ref)
    if outbound is None:
        return _result(False, f"出库单 {outbound_ref} 不存在", reason="outbound_not_found")
    vessel_id = as_id(values.get("vessel_id") or values.get("receiving_vessel_id"))
    if vessel_id is None:
        return _result(False, "必须指定接收船舶", reason="missing_vessel")
    if not vessel_supply_eligibility(vessel_id)["eligible"]:
        return _result(
            False,
            f"船舶{vessel_name(vessel_id)}不具备取用资格：{vessel_supply_eligibility(vessel_id)['reason']}",
            reason="receiving_vessel_ineligible",
        )
    assigned = as_id(outbound.get("实际核给"))
    if assigned is not None and assigned != vessel_id:
        return _result(
            False,
            f"出库单号 {outbound_no(outbound)} 已经核给{vessel_name(assigned)}，不能同时核给{vessel_name(vessel_id)}",
            reason="outbound_already_allocated",
            outbound=_outbound_view(outbound),
        )
    outbound["实际核给"] = vessel_id
    outbound["接收船"] = vessel_name(vessel_id)
    _append_event(outbound, "核给出库单", vessel_name(vessel_id))
    return _result(
        True,
        f"出库单 {outbound_no(outbound)} 已核给{vessel_name(vessel_id)}",
        outbound=_outbound_view(outbound),
        trace=outbound_trace(outbound_no(outbound)),
    )


# ── 登记加油校验 ──────────────────────────────────────────────────────

def validate_registration(
    entry: dict[str, Any],
    values: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """登记加油时校验补给保留单和实际取用对象；返回 ok=False 即拒绝确认。"""
    values = values or {}
    vessel_id = as_id(values.get("vessel_id") or entry.get("vessel_id"))

    if vessel_id is not None and is_vessel_deactivated(vessel_id):
        return _result(
            False,
            f"船舶{vessel_name(vessel_id)}已撤回登记/停用，停用期间不能为该船确认新的补给",
            reason="vessel_deactivated",
        )

    reservation_ref = (
        values.get("保留单号")
        or values.get("reservation_no")
        or entry.get("保留单号")
        or entry.get("reservation_no")
    )
    if reservation_ref in (None, ""):
        return _result(
            False,
            "没有有效预约：登记加油必须关联补给保留单（未提供保留单号）",
            reason="reservation_required",
        )
    reservation = find_reservation(reservation_ref)
    if reservation is None:
        return _result(
            False,
            f"没有有效预约：补给保留单 {reservation_ref} 不存在",
            reason="reservation_not_found",
        )

    status = str(reservation.get("status"))
    if status in CLOSED_RESERVATION_STATUSES:
        return _result(
            False,
            f"没有有效预约：保留单 {reservation_no(reservation)} 已经{status}",
            reason="reservation_closed",
            reservation=_reservation_view(reservation),
        )
    if status not in USABLE_RESERVATION_STATUSES:
        return _result(
            False,
            f"没有有效预约：保留单 {reservation_no(reservation)} 当前为{status}，尚未完成预约复核",
            reason="reservation_not_reviewed",
            reservation=_reservation_view(reservation),
        )

    expected_receiver = as_id(reservation.get("receiving_vessel_id")) or as_id(reservation.get("vessel_id"))
    if expected_receiver is not None and is_vessel_deactivated(expected_receiver):
        return _result(
            False,
            f"保留单 {reservation_no(reservation)} 的取用船{vessel_name(expected_receiver)}已停用，请先办理预约复核改配",
            reason="original_vessel_deactivated",
            reservation=_reservation_view(reservation),
        )
    if vessel_id is None:
        vessel_id = expected_receiver
        entry["vessel_id"] = vessel_id
    if vessel_id != expected_receiver:
        return _result(
            False,
            f"实际取用对象{vessel_name(vessel_id)}与保留单 {reservation_no(reservation)} 登记的取用船{vessel_name(expected_receiver)}不一致",
            reason="receiving_vessel_mismatch",
            reservation=_reservation_view(reservation),
        )

    outbound = _outbound_for_reservation(reservation)
    if outbound is not None:
        assigned = as_id(outbound.get("实际核给"))
        if assigned is not None and assigned != vessel_id:
            return _result(
                False,
                f"出库单号 {outbound_no(outbound)} 已核给{vessel_name(assigned)}，不能同时记给{vessel_name(vessel_id)}",
                reason="outbound_already_allocated",
                outbound=_outbound_view(outbound),
            )
        if str(outbound.get("status")) not in {ARRIVED_OUTBOUND_STATUS, SIGNED_OUTBOUND_STATUS}:
            return _result(
                False,
                f"保留单 {reservation_no(reservation)} 的油品尚未到岸（出库单状态：{outbound.get('status')}）",
                reason="outbound_not_arrived",
                outbound=_outbound_view(outbound),
            )

    quantity = as_number(values.get("加油数量"), as_number(entry.get("加油数量")))
    if quantity <= 0:
        return _result(False, "加油数量必须大于 0", reason="invalid_quantity")
    reserved_quantity = as_number(reservation.get("预约数量"))
    used_quantity = as_number(reservation.get("已登记数量"))
    if reserved_quantity > 0 and used_quantity + quantity > reserved_quantity + 1e-9:
        remaining = max(reserved_quantity - used_quantity, 0)
        return _result(
            False,
            f"加油数量 {clean_number(quantity)} 超过保留单剩余数量 {clean_number(remaining)}",
            reason="quantity_exceeds_reservation",
            reservation=_reservation_view(reservation),
        )

    # 这条加油记录记给实际取用船，而不是已经停用的原登记船。
    entry["vessel_id"] = vessel_id
    entry["保留单号"] = reservation_no(reservation)
    entry["reservation_no"] = reservation_no(reservation)
    entry["receiving_vessel_id"] = vessel_id
    if outbound is not None:
        entry["出库单号"] = outbound_no(outbound)
        outbound["实际核给"] = vessel_id
        outbound["接收船"] = vessel_name(vessel_id)

    reservation["已登记数量"] = clean_number(used_quantity + quantity)
    reservation["出库状态"] = SIGNED_OUTBOUND_STATUS
    if str(reservation.get("status")) in {"已复核", "已改配"}:
        reservation["status"] = "已交接"
    reservation["pending"] = False

    return _result(
        True,
        f"登记加油已关联保留单 {reservation_no(reservation)}，实际取用对象为{vessel_name(vessel_id)}",
        reason="validated",
        reservation=_reservation_view(reservation),
        outbound=_outbound_view(outbound) if outbound else None,
        receiving_vessel_id=vessel_id,
    )

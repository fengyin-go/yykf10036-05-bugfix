"""环境监测 → 风险防控的联动规则。

环境风险办理单以「监测区域 + 一段连续超限观测」为口径：
- 同一区域的一次高湿过程只生成一张办理单，重复触发返回原单；
- 不同区域各自成单，甲库的持续高湿不会把乙库的观测吞进来；
- 正常复测是这一段过程的终点，迟到补录也会按监测日期重新归段；
- 已忽略的波动不参与触发，也不会因此自动生成新单；
- 办理单即使解除，覆盖过的观测、责任人和确认历史都保留下来。
"""
from __future__ import annotations

import threading
from datetime import date, datetime
from typing import Any, Iterable

from app.store import store

# 同步触发与办理动作都会改同一批内存记录，用一把可重入锁保证并发下只落一张单。
DOMAIN_LOCK = threading.RLock()

SOURCE = "environment"
TEMP_LOW = 15.0
TEMP_HIGH = 25.0
HUMIDITY_LOW = 40.0
HUMIDITY_HIGH = 60.0


def now_text() -> str:
    return datetime.now().isoformat(timespec="seconds")


def today_text() -> str:
    return date.today().isoformat()


def _number(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def observation_date(row: dict[str, Any]) -> str:
    return _text(row.get("监测日期")) or _text(row.get("创建日期"))


def _sort_key(row: dict[str, Any]) -> tuple[str, int]:
    return (observation_date(row), int(row.get("id", 0) or 0))


def is_ignored(row: dict[str, Any]) -> bool:
    """被人工忽略的观测不参与风险触发。"""
    if row.get("忽略") is True:
        return True
    if _text(row.get("status")) == "已忽略":
        return True
    if _text(row.get("监测状态")) == "已忽略":
        return True
    return bool(_text(row.get("忽略原因")))


def threshold_findings(row: dict[str, Any]) -> list[str]:
    temp = _number(row.get("温度"))
    humidity = _number(row.get("湿度"))
    findings: list[str] = []
    if temp < TEMP_LOW:
        findings.append(f"温度过低({temp:g}°C<{TEMP_LOW:g}°C)")
    elif temp > TEMP_HIGH:
        findings.append(f"温度过高({temp:g}°C>{TEMP_HIGH:g}°C)")
    if humidity < HUMIDITY_LOW:
        findings.append(f"湿度过低({humidity:g}%<{HUMIDITY_LOW:g}%)")
    elif humidity > HUMIDITY_HIGH:
        findings.append(f"湿度过高({humidity:g}%>{HUMIDITY_HIGH:g}%)")
    return findings


def is_over_limit(row: dict[str, Any]) -> bool:
    return bool(threshold_findings(row))


def covered_ids(order: dict[str, Any]) -> list[int]:
    value = order.get("覆盖观测")
    ids: list[int] = []
    if isinstance(value, (list, tuple, set)):
        for item in value:
            try:
                ids.append(int(item))
            except (TypeError, ValueError):
                continue
    else:
        for item in _text(value or order.get("来源观测")).replace("，", ",").split(","):
            item = item.strip()
            if item.isdigit():
                ids.append(int(item))
    return sorted(set(ids))


def history_covered_ids(order: dict[str, Any]) -> list[int]:
    value = order.get("历史覆盖观测")
    ids: list[int] = []
    if isinstance(value, (list, tuple, set)):
        for item in value:
            try:
                ids.append(int(item))
            except (TypeError, ValueError):
                continue
    else:
        for item in _text(value).replace("，", ",").split(","):
            item = item.strip()
            if item.isdigit():
                ids.append(int(item))
    return sorted(set(ids) | set(covered_ids(order)))


def _set_covered(order: dict[str, Any], ids: Iterable[int]) -> None:
    values = sorted({int(item) for item in ids})
    order["覆盖观测"] = values
    order["来源观测"] = ",".join(str(item) for item in values)


def _order_number(order: dict[str, Any]) -> str:
    return _text(order.get("环境风险办理单号")) or f"ENV-{int(order.get('id', 0) or 0):04d}"


def is_environment_order(order: dict[str, Any]) -> bool:
    return (
        _text(order.get("来源模块")) == SOURCE
        or _text(order.get("触发来源")) == SOURCE
        or _text(order.get("风险类型")) == "环境异常"
    )


def environment_orders(
    *, zone: str | None = None, status: str | None = None,
    only_actionable: bool = False,
) -> list[dict[str, Any]]:
    rows = [
        row for row in store.rows("risk_control")
        if is_environment_order(row)
    ]
    if zone:
        rows = [row for row in rows if _text(row.get("防控对象") or row.get("监测区域")) == zone]
    if status:
        rows = [row for row in rows if _text(row.get("status")) == status]
    if only_actionable:
        rows = [row for row in rows if _text(row.get("status")) != "已解除"]
    return sorted(rows, key=lambda row: (int(row.get("id", 0) or 0)))


def order_snapshot(order: dict[str, Any]) -> dict[str, Any]:
    """给列表/联调接口返回的办理单快照，同时保留中文业务键和常用英文别名。"""
    risk_id = int(order.get("id", 0) or 0)
    status = _text(order.get("status"))
    snapshot = dict(order)
    snapshot.update({
        "id": risk_id,
        "risk_id": risk_id,
        "办理单号": _order_number(order),
        "环境风险办理单号": _order_number(order),
        "zone": _text(order.get("防控对象") or order.get("监测区域")),
        "监测区域": _text(order.get("防控对象") or order.get("监测区域")),
        "status": status,
        "防控状态": _text(order.get("防控状态")) or status,
        "覆盖观测": covered_ids(order),
        "历史覆盖观测": history_covered_ids(order),
        "来源观测": _text(order.get("来源观测")),
        "复测结论": _text(order.get("复测结论")) or "未复测",
        "历史确认人": (
            _text(order.get("历史确认人"))
            or _text(order.get("确认人"))
            or _text(order.get("最后确认人"))
        ),
        "最后确认人": _text(order.get("最后确认人")) or _text(order.get("确认人")),
        "责任人": _text(order.get("责任人")),
        "确认记录": list(order.get("确认记录") or []),
        "忽略原因": _text(order.get("忽略原因")),
        "可办理": status != "已解除",
        "actionable": status != "已解除",
    })
    return snapshot


def _env_rows_by_zone() -> dict[str, list[dict[str, Any]]]:
    zones: dict[str, list[dict[str, Any]]] = {}
    for row in store.rows("environment"):
        zone = _text(row.get("监测区域")) or "未命名"
        zones.setdefault(zone, []).append(row)
    return zones


def _episodes_for_zone(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按监测日期把同一区域观测切成「超限过程 + 正常复测终点」。"""
    observations = [row for row in rows if not is_ignored(row)]
    observations.sort(key=_sort_key)
    episodes: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for row in observations:
        if is_over_limit(row):
            if current is None:
                current = {"observations": [], "recovery": None}
            current["observations"].append(row)
        elif current is not None:
            current["recovery"] = row
            episodes.append(current)
            current = None
    if current is not None:
        episodes.append(current)
    return episodes


def _to_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _legacy_orders_for_zone(zone: str, used: set[int]) -> list[dict[str, Any]]:
    """兼容早期手工/已确认的环境风险单：没有覆盖观测时，优先复用到本区域第一段过程。"""
    rows = []
    for order in environment_orders():
        if int(order.get("id", 0) or 0) in used:
            continue
        order_zone = _text(order.get("防控对象") or order.get("监测区域"))
        if order_zone != zone:
            continue
        if covered_ids(order):
            continue
        if _text(order.get("来源模块")) == SOURCE:
            continue
        if _text(order.get("status")) == "已解除":
            continue
        rows.append(order)
    return sorted(rows, key=lambda row: int(row.get("id", 0) or 0))


def _previous_order(zone: str, before_id: int | None = None) -> dict[str, Any] | None:
    orders = [
        order for order in environment_orders(zone=zone)
        if before_id is None or int(order.get("id", 0) or 0) < before_id
    ]
    return orders[-1] if orders else None


def _new_order(zone: str, episode: dict[str, Any], actor: str | None) -> dict[str, Any]:
    rows = store.rows("risk_control")
    new_id = max((int(row.get("id", 0) or 0) for row in rows), default=0) + 1
    obs = episode["observations"]
    ids = sorted(int(row.get("id", 0) or 0) for row in obs)
    created_at = now_text()
    order = {
        "id": new_id,
        "防控对象": zone,
        "监测区域": zone,
        "风险类型": "环境异常",
        "风险等级": "高",
        "防控措施": "调整温湿度至正常范围",
        "检查周期": "每天",
        "责任人": "环境监测人员",
        "防控状态": "草稿",
        "备注说明": f"由环境监测模块自动触发：{zone} 共{len(obs)}条超限观测",
        "status": "草稿",
        "pending": True,
        "abnormal": True,
        "来源模块": SOURCE,
        "来源类型": "环境监测",
        "来源观测": ",".join(str(item) for item in ids),
        "覆盖观测": ids,
        "历史覆盖观测": list(ids),
        "触发批次": f"{zone}:{'-'.join(str(item) for item in ids)}",
        "环境风险办理单号": f"ENV-{new_id:04d}",
        "复测结论": "未复测",
        "确认记录": [],
        "历史确认人": "",
        "最后确认人": "",
        "创建人": actor or "系统",
        "创建时间": created_at,
        "更新时间": created_at,
        "首次观测日期": observation_date(obs[0]) if obs else "",
        "最近观测日期": observation_date(obs[-1]) if obs else "",
    }
    previous = _previous_order(zone)
    if previous is not None:
        order["前序办理单"] = int(previous.get("id", 0) or 0)
        order["前序办理单号"] = _order_number(previous)
        if _text(previous.get("责任人")):
            order["责任人"] = _text(previous.get("责任人"))
        order["备注说明"] = (
            f"{order['备注说明']}；承接{_order_number(previous)}之后的超限过程"
        )
    rows.append(order)
    return order


def _can_absorb(order: dict[str, Any], episode_ids: list[int]) -> bool:
    if _text(order.get("status")) != "已解除":
        return True
    if _text(order.get("解除方式")) == "复测恢复" or order.get("复测记录"):
        # 同一段过程在正常复测之前补录的超限观测，仍归原单。
        return True
    # 人工解除/忽略过的单不再吸收新观测，但也不会被翻新复活。
    return False


def _settled(order: dict[str, Any], episode_ids: list[int]) -> bool:
    """已解除的单完整覆盖这一段过程时不再重新建单，只保留历史。"""
    if _text(order.get("status")) != "已解除":
        return False
    return set(episode_ids).issubset(set(covered_ids(order)))


def _link_observation(row: dict[str, Any], order: dict[str, Any]) -> None:
    order_id = int(order.get("id", 0) or 0)
    row["环境风险办理单"] = order_id
    row["关联办理单"] = order_id
    previous = _text(row.get("历史办理单"))
    values = [item for item in previous.split(",") if item.strip()]
    if str(order_id) not in values:
        values.append(str(order_id))
    row["历史办理单"] = ",".join(values)


def _sync_order(order: dict[str, Any], zone: str, episode: dict[str, Any]) -> None:
    obs = episode["observations"]
    ids = sorted(int(row.get("id", 0) or 0) for row in obs)
    previous_covered = set(covered_ids(order))
    _set_covered(order, ids)
    order["历史覆盖观测"] = sorted(previous_covered | set(history_covered_ids(order)))
    order["防控对象"] = zone
    order["监测区域"] = zone
    order["来源模块"] = SOURCE
    order["来源类型"] = "环境监测"
    order["更新时间"] = now_text()
    order["首次观测日期"] = observation_date(obs[0]) if obs else ""
    order["最近观测日期"] = observation_date(obs[-1]) if obs else ""
    for row in obs:
        _link_observation(row, order)

    recovery = episode.get("recovery")
    if recovery is not None:
        recovery_id = int(recovery.get("id", 0) or 0)
        _link_observation(recovery, order)
        recovery["复测结论"] = "恢复正常"
        recovery["记录类型"] = recovery.get("记录类型") or "复测"
        order["复测记录"] = recovery_id
        order["复测日期"] = observation_date(recovery)
        order["复测温度"] = recovery.get("温度")
        order["复测湿度"] = recovery.get("湿度")
        order["复测结论"] = "恢复正常"
        if _text(order.get("status")) != "已解除":
            order["status"] = "已解除"
            order["pending"] = False
            order["abnormal"] = False
            order["防控状态"] = "已解除"
            order["解除方式"] = "复测恢复"
            order["解除日期"] = observation_date(recovery) or today_text()
    else:
        if not order.get("复测记录"):
            order["复测结论"] = "未复测"
        # 已解除的单不会因为翻新旧观测而重新变成待办；新的过程会另起一张单。
        if _text(order.get("status")) == "已解除":
            order["pending"] = False


def _update_order_fields_from_episode(order: dict[str, Any], episode: dict[str, Any]) -> None:
    obs = episode["observations"]
    if not obs:
        return
    count = len(obs)
    note = f"由环境监测模块自动触发：{order.get('防控对象')} 共{count}条超限观测"
    if order.get("前序办理单号"):
        note = f"{note}；承接{order['前序办理单号']}之后的超限过程"
    order["备注说明"] = note


def refresh_environment_orders(
    *,
    create_new: bool = True,
    zones: Iterable[str] | None = None,
    observation_ids: Iterable[int] | None = None,
) -> dict[str, Any]:
    """重新把环境观测归入办理单；正常复测、迟到补录、忽略都会在这里收敛。"""
    with DOMAIN_LOCK:
        selected_ids = {int(item) for item in (observation_ids or [])}
        rows_by_zone = _env_rows_by_zone()
        target_zones = list(dict.fromkeys(zones)) if zones else list(rows_by_zone)
        if selected_ids:
            target_zones = [
                zone for zone in target_zones
                if any(int(row.get("id", 0) or 0) in selected_ids for row in rows_by_zone.get(zone, []))
            ]

        created: list[int] = []
        updated: list[int] = []
        used_orders: set[int] = set()

        for zone in target_zones:
            episodes = _episodes_for_zone(rows_by_zone.get(zone, []))
            legacy = _legacy_orders_for_zone(zone, used_orders)
            for episode in episodes:
                episode_ids = sorted(int(row.get("id", 0) or 0) for row in episode["observations"])
                candidates = [
                    order for order in environment_orders(zone=zone)
                    if set(covered_ids(order)) & set(episode_ids)
                ]
                # 兼容既有数据：监测记录上已经写过关联办理单的，沿用那张单。
                for obs in episode["observations"]:
                    linked = _to_int(obs.get("关联办理单") or obs.get("环境风险办理单"))
                    if not linked:
                        continue
                    order = store.find("risk_control", linked)
                    if order is not None and is_environment_order(order):
                        candidates.append(order)
                candidates = [
                    order for order in candidates
                    if int(order.get("id", 0) or 0) not in used_orders
                ]
                candidates = list({int(order.get("id", 0) or 0): order for order in candidates}.values())
                candidates.sort(key=lambda row: int(row.get("id", 0) or 0))
                if candidates:
                    # 已由正常复测终结的单只承接复测日之前的观测，迟到补录会在复测后重新归段。
                    first_date = observation_date(episode["observations"][0])
                    candidates = [
                        order for order in candidates
                        if not (
                            order.get("复测日期")
                            and first_date > _text(order.get("复测日期"))
                        )
                    ]
                if candidates:
                    order = candidates[0]
                    if not _can_absorb(order, episode_ids):
                        if _settled(order, episode_ids):
                            used_orders.add(int(order.get("id", 0) or 0))
                            continue
                        order = None
                else:
                    order = None

                if order is None and legacy:
                    order = legacy.pop(0)

                if order is None:
                    if not create_new:
                        continue
                    if selected_ids and not (set(episode_ids) & selected_ids):
                        continue
                    order = _new_order(zone, episode, None)
                    created.append(int(order["id"]))
                    _sync_order(order, zone, episode)
                    _update_order_fields_from_episode(order, episode)
                    used_orders.add(int(order["id"]))
                    continue

                used_orders.add(int(order.get("id", 0) or 0))
                _sync_order(order, zone, episode)
                _update_order_fields_from_episode(order, episode)
                updated.append(int(order.get("id", 0) or 0))

        # 去重，保持返回顺序稳定
        created = list(dict.fromkeys(created))
        updated = list(dict.fromkeys(updated))
        return {"created": created, "updated": updated}


def trigger_environment_risk(
    *, zone: str | None = None, observation_ids: Iterable[int] | None = None,
    actor: str | None = None,
) -> dict[str, Any]:
    """幂等触发：同一批观测重放时返回已登记的办理单，不会重复登记。"""
    with DOMAIN_LOCK:
        selected_ids = {int(item) for item in (observation_ids or [])}
        rows_by_zone = _env_rows_by_zone()
        target_zones = [zone] if zone else list(rows_by_zone)
        if selected_ids:
            target_zones = [
                item for item in target_zones
                if any(int(row.get("id", 0) or 0) in selected_ids for row in rows_by_zone.get(item, []))
            ]

        result = refresh_environment_orders(
            create_new=True,
            zones=target_zones,
            observation_ids=selected_ids or None,
        )

        anomaly_count = 0
        for item in target_zones:
            for row in rows_by_zone.get(item, []):
                if is_ignored(row):
                    continue
                if selected_ids and int(row.get("id", 0) or 0) not in selected_ids:
                    continue
                if is_over_limit(row):
                    anomaly_count += 1

        relevant = [
            order for order in environment_orders()
            if _text(order.get("防控对象") or order.get("监测区域")) in target_zones
        ]
        if selected_ids:
            relevant = [
                order for order in relevant
                if set(history_covered_ids(order)) & selected_ids
            ]
        relevant_ids = [int(order.get("id", 0) or 0) for order in relevant]
        created = [item for item in result["created"] if item in relevant_ids]
        updated = [item for item in result["updated"] if item in relevant_ids]
        all_orders = [order_snapshot(order) for order in relevant]
        first_id = created[0] if created else (relevant_ids[-1] if relevant_ids else None)
        return {
            "triggered": bool(created),
            "created": bool(created),
            "reused": bool(updated) or bool(relevant_ids),
            "anomaly_count": anomaly_count,
            "new_risk_id": first_id,
            "risk_id": first_id,
            "risk_ids": relevant_ids,
            "created_risk_ids": created,
            "reused_risk_ids": updated,
            "orders": all_orders,
            "zones": target_zones,
        }


def _confirmer(values: dict[str, Any]) -> str:
    for key in ("确认人", "操作人", "办理人", "operator", "actor"):
        value = _text(values.get(key))
        if value:
            return value
    return "值班员"


def confirm_order(order: dict[str, Any], values: dict[str, Any] | None = None) -> tuple[dict[str, Any] | None, str]:
    values = values or {}
    measure = _text(values.get("防控措施")) or _text(order.get("防控措施"))
    if not measure or measure == "待制定":
        return None, "防控措施尚未制定无法确认请先填写防控措施"
    actor = _confirmer(values)
    order["防控措施"] = measure
    order["status"] = "已落实"
    order["pending"] = True
    order["abnormal"] = False
    order["防控状态"] = "已落实"
    at = now_text()
    record = {
        "动作": "确认措施",
        "确认人": actor,
        "防控措施": measure,
        "时间": at,
    }
    history = list(order.get("确认记录") or [])
    history.append(record)
    order["确认记录"] = history
    names = []
    for item in history:
        name = _text(item.get("确认人") if isinstance(item, dict) else item)
        if name and name not in names:
            names.append(name)
    order["历史确认人"] = "、".join(names)
    order["最后确认人"] = actor
    order["确认人"] = actor
    order["确认时间"] = at
    order["更新时间"] = at
    if _text(values.get("责任人")):
        order["责任人"] = _text(values.get("责任人"))
    return order, f"防控记录已确认措施（确认人：{actor}）"


def _find_order_for_zone(zone: str, preferred_id: int | None = None) -> dict[str, Any] | None:
    if preferred_id:
        order = store.find("risk_control", int(preferred_id))
        if order is not None and is_environment_order(order):
            return order
    candidates = environment_orders(zone=zone)
    active = [order for order in candidates if _text(order.get("status")) != "已解除"]
    if active:
        return active[-1]
    return candidates[-1] if candidates else None


def register_retest(
    order: dict[str, Any], values: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str]:
    """凭办理单登记复测：生成一条复测观测，并让办理单/监测清单同步收敛。"""
    values = values or {}
    zone = _text(values.get("监测区域")) or _text(order.get("防控对象") or order.get("监测区域"))
    covered = covered_ids(order)
    source = None
    preferred_source = _to_int(values.get("原观测") or values.get("来源观测"))
    if preferred_source:
        source = store.find("environment", preferred_source)
    if source is None and covered:
        source = store.find("environment", covered[-1])
    if source is None:
        source = next(
            (row for row in reversed(store.rows("environment")) if _text(row.get("监测区域")) == zone),
            None,
        )

    temp = _text(values.get("温度"))
    humidity = _text(values.get("湿度"))
    if not temp and source is not None:
        temp = _text(source.get("温度"))
    if not humidity and source is not None:
        humidity = _text(source.get("湿度"))
    if not humidity:
        return None, None, "请填写复测湿度"
    date_text = _text(values.get("监测日期")) or today_text()
    retest = {
        "id": max((int(row.get("id", 0) or 0) for row in store.rows("environment")), default=0) + 1,
        "监测区域": zone,
        "温度": temp,
        "湿度": humidity,
        "光照强度": _text(values.get("光照强度")) or (_text(source.get("光照强度")) if source else ""),
        "污染物": _text(values.get("污染物")) or (_text(source.get("污染物")) if source else ""),
        "监测日期": date_text,
        "监测状态": "异常" if threshold_findings({"温度": temp, "湿度": humidity}) else "正常",
        "备注说明": _text(values.get("备注说明")) or _text(values.get("remark")) or f"凭{_order_number(order)}登记复测",
        "status": "草稿",
        "pending": True,
        "abnormal": bool(threshold_findings({"温度": temp, "湿度": humidity})),
        "记录类型": "复测",
        "关联办理单": int(order.get("id", 0) or 0),
        "操作人": _confirmer(values),
        "创建时间": now_text(),
    }
    store.rows("environment").append(retest)
    if source is not None:
        source["复测记录"] = retest["id"]
        source["复测结论"] = retest["监测状态"] if retest["监测状态"] == "异常" else "恢复正常"
        source["复测日期"] = date_text

    refresh_environment_orders(create_new=True, zones=[zone])
    # 复测若发生在人工解除之后，可能形成新一段过程；优先返回承接本次复测的那张单。
    linked = store.find("risk_control", int(order.get("id", 0) or 0))
    related = None
    if linked is not None:
        related_ids = set(covered_ids(linked)) | ({_to_int(linked.get("复测记录"))} if linked.get("复测记录") else set())
        if retest["id"] in related_ids:
            related = linked
    if related is None:
        for candidate in environment_orders(zone=zone):
            related_ids = set(covered_ids(candidate)) | ({_to_int(candidate.get("复测记录"))} if candidate.get("复测记录") else set())
            if retest["id"] in related_ids:
                related = candidate
                break
    if related is None:
        related = linked or order

    retest["办理单号"] = _order_number(related)
    if retest["abnormal"]:
        related["复测记录"] = retest["id"]
        related["复测日期"] = date_text
        related["复测温度"] = temp
        related["复测湿度"] = humidity
        related["复测结论"] = "仍超标"
        related["更新时间"] = now_text()
        if _text(related.get("status")) != "已解除":
            related["pending"] = True
            related["abnormal"] = True
        message = f"{_order_number(related)} 已登记复测：仍超标，风险继续待办"
    else:
        retest["复测结论"] = "恢复正常"
        message = f"{_order_number(related)} 已登记复测：恢复正常，风险已解除"
    retest["办理单状态"] = _text(related.get("status"))
    return retest, related, message


def ignore_observations(
    order: dict[str, Any], values: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, str]:
    values = values or {}
    reason = (
        _text(values.get("忽略原因"))
        or _text(values.get("原因"))
        or _text(values.get("remark"))
    )
    if not reason:
        return None, "请填写忽略原因"
    actor = _confirmer(values)
    at = now_text()
    explicit = values.get("观测") or values.get("observation_ids")
    ids: list[int] = []
    if isinstance(explicit, (list, tuple, set)):
        ids = [_to_int(item) for item in explicit if _to_int(item)]
    elif _text(explicit):
        ids = [
            int(item) for item in _text(explicit).replace("，", ",").split(",")
            if item.strip().isdigit()
        ]
    if not ids:
        ids = covered_ids(order)
    if not ids:
        return None, "办理单没有可忽略的观测"
    for obs_id in ids:
        row = store.find("environment", obs_id)
        if row is None:
            continue
        row["status"] = "已忽略"
        row["pending"] = False
        row["abnormal"] = False
        row["监测状态"] = "已忽略"
        row["忽略"] = True
        row["忽略原因"] = reason
        row["忽略人"] = actor
        row["忽略时间"] = at
        _link_observation(row, order)

    order["忽略原因"] = reason
    order["忽略人"] = actor
    order["忽略时间"] = at
    order["更新时间"] = at
    remaining = [
        obs_id for obs_id in covered_ids(order)
        if (row := store.find("environment", obs_id)) is not None and not is_ignored(row)
    ]
    if not remaining:
        order["status"] = "已解除"
        order["pending"] = False
        order["abnormal"] = False
        order["防控状态"] = "已解除"
        order["解除方式"] = "忽略波动"
        order["解除日期"] = today_text()
        order["复测结论"] = "已忽略"
        message = f"{_order_number(order)} 已登记忽略原因并解除"
    else:
        order["复测结论"] = order.get("复测结论") or "部分观测已忽略"
        message = f"{_order_number(order)} 已登记忽略原因，其余观测仍需办理"
    refresh_environment_orders(create_new=False, zones=[_text(order.get("防控对象"))])
    return order, message


def ignore_environment_row(
    row: dict[str, Any], values: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, str]:
    values = values or {}
    reason = (
        _text(values.get("忽略原因"))
        or _text(values.get("原因"))
        or _text(values.get("remark"))
    )
    if not reason:
        return None, "请填写忽略原因"
    actor = _confirmer(values)
    at = now_text()
    order = None
    preferred = _to_int(values.get("办理单") or values.get("办理单号") or values.get("risk_id"))
    if preferred:
        order = store.find("risk_control", preferred)
    if order is None:
        linked = _to_int(row.get("关联办理单") or row.get("环境风险办理单"))
        if linked:
            order = store.find("risk_control", linked)
    if order is None:
        zone = _text(row.get("监测区域"))
        for candidate in environment_orders(zone=zone):
            if int(row.get("id", 0) or 0) in (set(covered_ids(candidate)) | {_to_int(candidate.get("复测记录"))}):
                order = candidate
                break
    row["status"] = "已忽略"
    row["pending"] = False
    row["abnormal"] = False
    row["监测状态"] = "已忽略"
    row["忽略"] = True
    row["忽略原因"] = reason
    row["忽略人"] = actor
    row["忽略时间"] = at
    if order is not None:
        order["忽略原因"] = reason
        order["忽略人"] = actor
        order["忽略时间"] = at
        order["更新时间"] = at
        _link_observation(row, order)
        remaining = [
            obs_id for obs_id in covered_ids(order)
            if (other := store.find("environment", obs_id)) is not None and not is_ignored(other)
        ]
        if not remaining:
            order["status"] = "已解除"
            order["pending"] = False
            order["abnormal"] = False
            order["防控状态"] = "已解除"
            order["解除方式"] = "忽略波动"
            order["解除日期"] = today_text()
            order["复测结论"] = "已忽略"
        refresh_environment_orders(create_new=False, zones=[_text(row.get("监测区域"))])
        return row, f"监测记录已忽略：{reason}（办理单{_order_number(order)}）"
    refresh_environment_orders(create_new=False, zones=[_text(row.get("监测区域"))])
    return row, f"监测记录已忽略：{reason}"


def manual_resolve(order: dict[str, Any], values: dict[str, Any] | None = None) -> tuple[dict[str, Any], str]:
    values = values or {}
    actor = _confirmer(values)
    at = now_text()
    order["status"] = "已解除"
    order["pending"] = False
    order["abnormal"] = False
    order["防控状态"] = "已解除"
    order["解除方式"] = "人工解除"
    order["解除日期"] = _text(values.get("监测日期")) or today_text()
    order["解除人"] = actor
    order["解除时间"] = at
    order["更新时间"] = at
    return order, f"防控记录已解除风险（办理人：{actor}）"


def find_order_for_observation(row: dict[str, Any], values: dict[str, Any] | None = None) -> dict[str, Any] | None:
    values = values or {}
    preferred = _to_int(
        values.get("办理单") or values.get("办理单号")
        or values.get("risk_id") or values.get("环境风险办理单")
    )
    if preferred:
        order = store.find("risk_control", preferred)
        if order is not None:
            return order
    linked = _to_int(row.get("关联办理单") or row.get("环境风险办理单"))
    if linked:
        order = store.find("risk_control", linked)
        if order is not None:
            return order
    zone = _text(row.get("监测区域"))
    obs_id = int(row.get("id", 0) or 0)
    for order in environment_orders(zone=zone):
        if obs_id in covered_ids(order):
            return order
    return _find_order_for_zone(zone)

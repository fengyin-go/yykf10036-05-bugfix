"""environment领域服务：监测登记、复核，以及凭环境风险办理单登记复测/忽略。"""
from __future__ import annotations

from typing import Any

from app.services import env_risk
from app.services.base import BaseModuleService
from app.store import store


class EnvironmentService(BaseModuleService):
    MODULE = "environment"
    ENTITY = "监测记录"
    OPERATION_TERM = "确认记录"
    LIST_FIELDS = ["监测区域", "温度", "湿度", "光照强度", "污染物", "监测日期", "监测状态", "备注说明"]
    REQUIRED_FIELDS = ["监测区域", "温度", "湿度"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已忽略"]
    ACTION_RULES = {"确认记录": "已确认", "标注异常": "草稿", "忽略波动": "已忽略"}
    NEGATIVE_ACTIONS = ["忽略波动"]

    TEMP_LOW = env_risk.TEMP_LOW
    TEMP_HIGH = env_risk.TEMP_HIGH
    HUMIDITY_LOW = env_risk.HUMIDITY_LOW
    HUMIDITY_HIGH = env_risk.HUMIDITY_HIGH

    # ------------------------------------------------------------------ 查询
    def check_threshold(self, entry_id: int) -> dict[str, Any]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": "记录不存在"}
        temp = float(entry.get("温度", 0))
        humidity = float(entry.get("湿度", 0))
        anomalies = env_risk.threshold_findings(entry)
        return {"ok": len(anomalies) == 0, "anomalies": anomalies, "temp": temp, "humidity": humidity}

    def get_anomaly_records(self) -> list[dict[str, Any]]:
        return [row for row in store.rows(self.MODULE) if env_risk.is_over_limit(row)]

    def zone_summary(self) -> dict[str, Any]:
        rows = store.rows(self.MODULE)
        zones: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            zone = row.get("监测区域", "未命名")
            zones.setdefault(zone, []).append(row)
        result = {}
        for zone, records in zones.items():
            latest = records[-1] if records else {}
            open_orders = [
                order for order in env_risk.environment_orders(zone=zone, only_actionable=True)
            ]
            result[zone] = {
                "temp": latest.get("温度"),
                "humidity": latest.get("湿度"),
                "records": len(records),
                "active_risks": len(open_orders),
                "risk_orders": [env_risk.order_snapshot(order) for order in open_orders],
            }
        return result

    # ------------------------------------------------------------------ 登记
    def _duplicate(self, values: dict[str, Any]) -> dict[str, Any] | None:
        """同一区域、同一监测日期、同一温湿度的观测只保留一条，重试时找回原记录。"""
        zone = str(values.get("监测区域") or "").strip()
        date_text = str(values.get("监测日期") or "").strip()
        temp = str(values.get("温度") or "").strip()
        humidity = str(values.get("湿度") or "").strip()
        if not (zone and date_text and temp and humidity):
            return None
        for row in store.rows(self.MODULE):
            if (
                str(row.get("监测区域") or "").strip() == zone
                and str(row.get("监测日期") or "").strip() == date_text
                and str(row.get("温度") or "").strip() == temp
                and str(row.get("湿度") or "").strip() == humidity
            ):
                return row
        return None

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        with env_risk.DOMAIN_LOCK:
            duplicate = self._duplicate(values)
            if duplicate is not None:
                # 返回副本并打上标记，避免把内部标记写进仓库。
                snapshot = dict(duplicate)
                snapshot["_deduplicated"] = True
                return snapshot, []
            entry, missing = super().create_entry(values)
            if entry is None:
                return None, missing
            entry["监测状态"] = "异常" if env_risk.is_over_limit(entry) else "正常"
            entry["abnormal"] = env_risk.is_over_limit(entry)
            entry["记录类型"] = values.get("记录类型") or "例行监测"
            if values.get("操作人"):
                entry["操作人"] = values.get("操作人")
            if str(values.get("忽略原因") or "").strip():
                # 登记时就写明忽略原因的观测只归档，不自动发办理单。
                entry["忽略"] = True
                entry["忽略原因"] = str(values.get("忽略原因")).strip()
                entry["忽略人"] = str(values.get("操作人") or values.get("忽略人") or "值班员")
                entry["忽略时间"] = env_risk.now_text()
                entry["status"] = "已忽略"
                entry["pending"] = False
                entry["abnormal"] = False
                entry["监测状态"] = "已忽略"
            if values.get("关联办理单") not in (None, ""):
                entry["关联办理单"] = env_risk._to_int(values.get("关联办理单"))
            # 超限观测自动进入本区域的办理单；正常复测则收敛既有办理单。
            # 已忽略的波动只归档，不触发新办理单。
            auto_trigger = (
                env_risk.is_over_limit(entry)
                and not env_risk.is_ignored(entry)
                and str(values.get("记录类型") or "") != "复测"
            )
            env_risk.refresh_environment_orders(
                create_new=auto_trigger, zones=[str(entry.get("监测区域") or "")])
            return entry, []

    # ------------------------------------------------------------------ 动作
    def run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        values = values or {}
        with env_risk.DOMAIN_LOCK:
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

            if action == "登记复测":
                order = env_risk.find_order_for_observation(entry, values)
                if order is None:
                    return None, "未找到可登记复测的环境风险办理单"
                retest, _related, message = env_risk.register_retest(order, values)
                return retest, message

            if action == "忽略波动":
                reason = (
                    str(values.get("忽略原因") or values.get("原因") or values.get("remark") or "").strip()
                )
                if not reason:
                    return None, "请填写忽略原因"
                row, message = env_risk.ignore_environment_row(entry, values)
                return row, message

            if action == "标注异常":
                threshold = self.check_threshold(entry_id)
                if threshold["ok"]:
                    return entry, "环境数据在正常范围内，不需要标注异常"
                entry["abnormal"] = True
                entry["监测状态"] = entry.get("监测状态") or "异常"
                return entry, f"{self.ENTITY}已标注异常"

            target = self.ACTION_RULES.get(action)
            if target is None:
                return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

            if action == "确认记录":
                actor = env_risk._confirmer(values)
                entry["确认人"] = actor
                entry["确认时间"] = env_risk.now_text()
            entry["status"] = target
            entry["pending"] = target != self.STATUS_ORDER[-1]
            entry["abnormal"] = action in self.NEGATIVE_ACTIONS or entry.get("abnormal", False)
            if action == "确认记录":
                entry["监测状态"] = "异常" if env_risk.is_over_limit(entry) else "正常"
            # 确认/恢复观测后让办理单同步，但人工确认本身不自动新建办理单。
            env_risk.refresh_environment_orders(
                create_new=False,
                zones=[str(entry.get("监测区域") or "")],
                observation_ids=[int(entry.get("id", 0) or 0)],
            )
            return entry, f"{self.ENTITY}已{action}"

    # ------------------------------------------------------------------ 联动
    def risk_orders(self, entry_id: int) -> list[dict[str, Any]]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return []
        linked = env_risk._to_int(entry.get("关联办理单") or entry.get("环境风险办理单"))
        if linked:
            order = store.find("risk_control", linked)
            return [env_risk.order_snapshot(order)] if order else []
        orders = [
            order for order in env_risk.environment_orders(zone=str(entry.get("监测区域") or ""))
            if int(entry.get("id", 0) or 0) in env_risk.history_covered_ids(order)
        ]
        return [env_risk.order_snapshot(order) for order in orders]

    def domain_snapshot(self) -> dict[str, Any]:
        snapshot = super().domain_snapshot()
        snapshot["active_environment_risks"] = len(
            env_risk.environment_orders(only_actionable=True))
        return snapshot

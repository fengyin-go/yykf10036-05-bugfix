"""risk_control领域服务：环境风险办理单的触发、确认、复测与忽略。"""
from __future__ import annotations

from typing import Any

from app.services import env_risk
from app.services.base import BaseModuleService
from app.store import store


class RiskControlService(BaseModuleService):
    MODULE = "risk_control"
    ENTITY = "防控记录"
    OPERATION_TERM = "确认措施"
    LIST_FIELDS = ["防控对象", "风险类型", "风险等级", "防控措施", "检查周期", "责任人", "防控状态", "备注说明"]
    REQUIRED_FIELDS = ["防控对象", "风险类型", "风险等级"]
    STATUS_ORDER = ["草稿", "待确认", "已落实", "已解除"]
    ACTION_RULES = {"确认措施": "已落实", "升级防控": "草稿", "解除风险": "已解除"}
    NEGATIVE_ACTIONS = []

    LEVEL_ORDER = {"低": 1, "中": 2, "高": 3, "紧急": 4}

    def level_breakdown(self) -> dict[str, int]:
        rows = store.rows(self.MODULE)
        breakdown: dict[str, int] = {}
        for row in rows:
            level = row.get("风险等级", "未标注")
            breakdown[level] = breakdown.get(level, 0) + 1
        return dict(sorted(breakdown.items(), key=lambda kv: self.LEVEL_ORDER.get(kv[0], 0), reverse=True))

    def active_risks(self) -> list[dict[str, Any]]:
        rows = store.rows(self.MODULE)
        risks = [row for row in rows if row.get("status") != "已解除"]
        return sorted(risks, key=lambda r: self.LEVEL_ORDER.get(r.get("风险等级", ""), 0), reverse=True)

    # ------------------------------------------------------------------ 触发
    def trigger_from_environment(
        self, *, zone: str | None = None, observation_ids: list[int] | None = None,
    ) -> dict[str, Any]:
        """按区域归并触发环境风险办理单；同一批观测重放只返回原单。"""
        return env_risk.trigger_environment_risk(zone=zone, observation_ids=observation_ids)

    def check_cross_module_risks(self) -> dict[str, Any]:
        mat_rows = store.rows("material")
        low_stock = [m for m in mat_rows if m.get("status") == "已入库" and int(m.get("现存数量", 0)) < 5]
        loan_rows = store.rows("loan_manage")
        overdue = [l for l in loan_rows if l.get("status") == "借出中"]
        env_anomalies = []
        for row in store.rows("environment"):
            if env_risk.is_over_limit(row) and not env_risk.is_ignored(row):
                env_anomalies.append(row)
        return {"material_low_stock": len(low_stock), "overdue_loans": len(overdue),
                "environment_anomalies": len(env_anomalies),
                "total_risk_signals": len(low_stock) + len(overdue) + len(env_anomalies)}

    def environment_orders(self) -> list[dict[str, Any]]:
        return [env_risk.order_snapshot(order) for order in env_risk.environment_orders()]

    def environment_order(self, risk_id: int) -> dict[str, Any] | None:
        order = store.find(self.MODULE, int(risk_id))
        if order is None or not env_risk.is_environment_order(order):
            return None
        return env_risk.order_snapshot(order)

    # ------------------------------------------------------------------ 动作
    def run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        values = values or {}
        with env_risk.DOMAIN_LOCK:
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

            if action == "确认措施":
                return env_risk.confirm_order(entry, values)

            if action == "登记复测":
                retest, related, message = env_risk.register_retest(entry, values)
                return related, message

            if action == "忽略波动":
                order, message = env_risk.ignore_observations(entry, values)
                return order, message

            if action == "登记忽略原因":
                order, message = env_risk.ignore_observations(entry, values)
                return order, message

            if action == "解除风险":
                order, message = env_risk.manual_resolve(entry, values)
                return order, message

            target = self.ACTION_RULES.get(action)
            if target is None:
                return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
            entry["status"] = target
            entry["pending"] = target != self.STATUS_ORDER[-1]
            entry["abnormal"] = action in self.NEGATIVE_ACTIONS
            if action == "升级防控":
                entry["pending"] = True
            return entry, f"{self.ENTITY}已{action}"

    def domain_snapshot(self) -> dict[str, Any]:
        snapshot = super().domain_snapshot()
        snapshot["environment_orders"] = len(env_risk.environment_orders())
        snapshot["actionable_environment_orders"] = len(
            env_risk.environment_orders(only_actionable=True))
        return snapshot

"""跨模块协作路由：提供跨业务模块的数据流查询与触发API。"""
from __future__ import annotations
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from app.services import SERVICES, env_risk, service_for
from app.store import store

router = APIRouter(prefix="/api/cross", tags=["跨模块协作"])


@router.get("/summary")
def cross_module_summary() -> dict[str, Any]:
    """获取所有模块的跨模块联动状态摘要。"""
    modules = []
    for key, svc in SERVICES.items():
        snapshot = svc.domain_snapshot()
        modules.append({"module": key, "entity": snapshot["entity"], "count": snapshot["count"],
                        "by_status": snapshot["by_status"], "abnormal": snapshot["abnormal"]})
    # disease → plan 关联
    eval_svc = service_for("condition_eval")
    plan_svc = service_for("restoration_plan")
    rt_svc = service_for("risk_control")
    mat_svc = service_for("material")

    confirmed_evals = eval_svc.get_confirmed_evals() if eval_svc and hasattr(eval_svc,'get_confirmed_evals') else []
    approved_plans = plan_svc.get_approved_plans() if plan_svc and hasattr(plan_svc,'get_approved_plans') else []
    low_stock = mat_svc.check_low_stock() if mat_svc and hasattr(mat_svc,'check_low_stock') else []
    active_risks = rt_svc.active_risks() if rt_svc and hasattr(rt_svc,'active_risks') else []

    return {"modules": modules,
            "cross_links": [{"from": "condition_eval", "to": "restoration_plan", "count": len(confirmed_evals),
                            "desc": "已确认评估可供生成方案"},
                           {"from": "restoration_plan", "to": "treatment", "count": len(approved_plans),
                            "desc": "已批准方案待修复实施"},
                           {"from": "restoration_plan", "to": "material", "count": len(approved_plans),
                            "desc": "已批准方案需材料领用"},
                           {"from": "environment", "to": "risk_control", "count": len(active_risks),
                            "desc": "环境监测异常触发风险"}],
            "alerts": [{"type": "low_stock", "count": len(low_stock),
                        "message": f"{len(low_stock)}种材料储量不足" if low_stock else "材料储量正常"},
                       {"type": "active_risks", "count": len(active_risks),
                        "message": f"{len(active_risks)}项活跃风险待处理" if active_risks else "无活跃风险"}]}


@router.get("/eval-to-plan/{relic_name}")
def eval_to_plan(relic_name: str) -> dict[str, Any]:
    """病害评估→修复方案数据流：查询特定文物的评估与方案关联。"""
    eval_svc = service_for("condition_eval")
    plan_svc = service_for("restoration_plan")
    if not eval_svc or not plan_svc:
        raise HTTPException(404, "必需模块不存在")
    evals = eval_svc.get_evals_by_relic(relic_name) if hasattr(eval_svc,'get_evals_by_relic') else []
    plans = plan_svc.get_plans_by_relic(relic_name) if hasattr(plan_svc,'get_plans_by_relic') else []
    return {"relic": relic_name, "evals": evals, "plans": plans,
            "has_confirmed_eval": any(e.get("status")=="已确认" for e in evals),
            "has_approved_plan": any(p.get("status")=="已批准" for p in plans)}


@router.get("/plan-to-material/{relic_name}")
def plan_to_material(relic_name: str) -> dict[str, Any]:
    """修复方案→材料领用数据流：查询方案和关联材料。"""
    plan_svc = service_for("restoration_plan")
    if not plan_svc or not hasattr(plan_svc, 'suggest_material_requisition'):
        raise HTTPException(404, "必需模块不存在或方法未实现")
    result = plan_svc.suggest_material_requisition(relic_name)
    return result


@router.get("/treatment-validation/{entry_id}")
def treatment_validation(entry_id: int) -> dict[str, Any]:
    """修复实施→材料消耗校验：验收前检查材料储量。"""
    svc = service_for("treatment")
    if not svc or not hasattr(svc, 'validate_materials_available'):
        raise HTTPException(404, "治疗服务不存在或方法未实现")
    result = svc.validate_materials_available(entry_id)
    return result


@router.get("/env-to-risk")
def env_to_risk(
    zone: str | None = None,
    observation_ids: str | None = None,
) -> dict[str, Any]:
    """环境监测→风险防控：按区域触发（或重放找回）环境风险办理单。"""
    return _trigger_environment_risk(zone, observation_ids)


class EnvRiskTrigger(BaseModel):
    zone: str | None = None
    observation_ids: list[int] = Field(default_factory=list)
    # 也接受直接重放监测页面提交的一批观测内容
    observations: list[dict[str, Any]] = Field(default_factory=list)


@router.post("/env-to-risk")
def env_to_risk_post(payload: EnvRiskTrigger) -> dict[str, Any]:
    """同一批超限观测重复提交时只产生一张办理单，重试返回已登记的单。"""
    ids = list(payload.observation_ids)
    if not ids and payload.observations:
        ids = _observation_ids_from_payload(payload.observations)
    return _trigger_environment_risk(payload.zone, ids)


@router.post("/environment/{entry_id}/risk")
def observation_risk(entry_id: int) -> dict[str, Any]:
    """单条监测记录的办理单回查：返回它关联的办理单和确认历史。"""
    env_svc = service_for("environment")
    if env_svc is None:
        raise HTTPException(404, "环境监测模块不存在")
    return {"observation_id": entry_id, "orders": env_svc.risk_orders(entry_id)}


@router.get("/risk-orders")
def risk_orders(
    zone: str | None = None,
    status: str | None = None,
    actionable: bool = False,
) -> dict[str, Any]:
    """环境风险办理单清单，可供监测页面回查复核结论。"""
    rt_svc = service_for("risk_control")
    if rt_svc is None:
        raise HTTPException(404, "风险防控模块不存在")
    orders = env_risk.environment_orders(
        zone=zone, status=status, only_actionable=actionable)
    return {"items": [env_risk.order_snapshot(order) for order in orders], "total": len(orders)}


@router.get("/risk-orders/{risk_id}")
def risk_order_detail(risk_id: int) -> dict[str, Any]:
    rt_svc = service_for("risk_control")
    if rt_svc is None:
        raise HTTPException(404, "风险防控模块不存在")
    order = rt_svc.environment_order(risk_id)
    if order is None:
        raise HTTPException(404, f"环境风险办理单 {risk_id} 不存在或不是环境触发")
    observations = []
    for obs_id in order.get("历史覆盖观测") or []:
        row = store.find("environment", int(obs_id))
        if row is not None:
            observations.append(row)
    retest_id = env_risk._to_int(order.get("复测记录"))
    retest = store.find("environment", retest_id) if retest_id else None
    return {"order": order, "observations": observations, "retest": retest}


def _observation_ids_from_payload(observations: list[dict[str, Any]]) -> list[int]:
    ids: list[int] = []
    for item in observations:
        obs_id = env_risk._to_int(item.get("id") or item.get("观测编号"))
        if obs_id:
            ids.append(obs_id)
            continue
        zone = str(item.get("监测区域") or "").strip()
        date_text = str(item.get("监测日期") or "").strip()
        temp = str(item.get("温度") or "").strip()
        humidity = str(item.get("湿度") or "").strip()
        for row in store.rows("environment"):
            if (
                str(row.get("监测区域") or "").strip() == zone
                and str(row.get("监测日期") or "").strip() == date_text
                and str(row.get("温度") or "").strip() == temp
                and str(row.get("湿度") or "").strip() == humidity
            ):
                ids.append(int(row.get("id", 0) or 0))
                break
    return ids


def _trigger_environment_risk(zone: str | None, observation_ids) -> dict[str, Any]:
    rt_svc = service_for("risk_control")
    if not rt_svc or not hasattr(rt_svc, 'trigger_from_environment'):
        raise HTTPException(404, "必需模块不存在或方法未实现")
    ids: list[int] = []
    if isinstance(observation_ids, str):
        for item in observation_ids.replace("，", ",").split(","):
            item = item.strip()
            if item.isdigit():
                ids.append(int(item))
    elif observation_ids:
        ids = [env_risk._to_int(item) for item in observation_ids if env_risk._to_int(item)]
    return rt_svc.trigger_from_environment(zone=zone or None, observation_ids=ids or None)


@router.get("/cross-risks")
def cross_risks() -> dict[str, Any]:
    """多模块风险综合扫描。"""
    rt_svc = service_for("risk_control")
    if not rt_svc or not hasattr(rt_svc, 'check_cross_module_risks'):
        raise HTTPException(404, "风险模块不存在或方法未实现")
    result = rt_svc.check_cross_module_risks()
    return result


@router.get("/exhibition-transport/{exhibit_id}")
def exhibition_transport(exhibit_id: int) -> dict[str, Any]:
    """展出管理→运输记录校验。"""
    svc = service_for("exhibition")
    if not svc or not hasattr(svc, 'check_transport_ready'):
        raise HTTPException(404, "必需模块不存在或方法未实现")
    result = svc.check_transport_ready(exhibit_id)
    return result


@router.get("/loan-insurance/{relic_name}")
def loan_insurance(relic_name: str) -> dict[str, Any]:
    """借展管理→保险状态校验。"""
    svc = service_for("loan_manage")
    if not svc or not hasattr(svc, 'check_insurance_active'):
        raise HTTPException(404, "必需模块不存在或方法未实现")
    result = {"relic": relic_name, "insurance_active": svc.check_insurance_active(relic_name)}
    return result


@router.get("/expert-plan-revision/{relic_name}")
def expert_plan_revision(relic_name: str) -> dict[str, Any]:
    """专家会审→修复方案修改建议。"""
    svc = service_for("expert_review")
    if not svc or not hasattr(svc, 'suggest_plan_revision'):
        raise HTTPException(404, "必需模块不存在或方法未实现")
    result = svc.suggest_plan_revision(relic_name)
    return result
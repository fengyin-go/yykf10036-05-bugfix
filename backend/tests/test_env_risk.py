"""环境监测 → 风险防控联动回归测试（标准库 unittest，无需额外依赖）。

运行：cd backend && .venv/bin/python -m unittest discover -s tests -v
"""
from __future__ import annotations

import concurrent.futures
import unittest

from app.services import env_risk, service_for
from app.store import store


class EnvRiskFlowTest(unittest.TestCase):
    def setUp(self) -> None:
        store.reset()
        self.env = service_for("environment")
        self.risk = service_for("risk_control")

    def _observe(self, zone: str, date: str, humidity: str, temp: str = "21", **extra):
        values = {
            "监测区域": zone, "温度": temp, "湿度": humidity,
            "监测日期": date, **extra,
        }
        entry, missing = self.env.create_entry(values)
        self.assertIsNotNone(entry, missing)
        entry.pop("_deduplicated", None)
        return entry

    def _orders(self, zone: str):
        return env_risk.environment_orders(zone=zone)

    def test_replay_same_observation_is_idempotent(self) -> None:
        first = self._observe("甲库", "2026-11-01", "66")
        again, missing = self.env.create_entry({
            "监测区域": "甲库", "温度": "21", "湿度": "66", "监测日期": "2026-11-01"})
        self.assertEqual(missing, [])
        self.assertEqual(first["id"], again["id"])
        self.assertTrue(again.pop("_deduplicated", False))
        self.assertEqual(
            len([r for r in store.rows("environment") if r.get("监测日期") == "2026-11-01"]), 1)

        t1 = self.risk.trigger_from_environment(zone="甲库", observation_ids=[first["id"]])
        t2 = self.risk.trigger_from_environment(zone="甲库", observation_ids=[first["id"]])
        self.assertEqual(t1["risk_id"], t2["risk_id"])
        self.assertFalse(t2["created"])
        self.assertEqual(len(self._orders("甲库")), 1)

    def test_concurrent_trigger_creates_single_order(self) -> None:
        obs = self._observe("甲库", "2026-11-01", "66")
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(
                lambda _: self.risk.trigger_from_environment(
                    zone="甲库", observation_ids=[obs["id"]]),
                range(16)))
        self.assertEqual(len(self._orders("甲库")), 1, results)
        self.assertEqual({r["risk_id"] for r in results}, {results[0]["risk_id"]})

    def test_zones_are_not_merged(self) -> None:
        a = self._observe("甲库", "2026-11-01", "66")
        b = self._observe("乙库", "2026-11-01", "75")
        ta = self.risk.trigger_from_environment(zone="甲库", observation_ids=[a["id"]])
        tb = self.risk.trigger_from_environment(zone="乙库", observation_ids=[b["id"]])
        self.assertNotEqual(ta["risk_id"], tb["risk_id"])
        self.assertEqual(env_risk.covered_ids(store.find("risk_control", ta["risk_id"])), [a["id"]])
        self.assertEqual(env_risk.covered_ids(store.find("risk_control", tb["risk_id"])), [b["id"]])

    def test_ignored_fluctuation_never_triggers(self) -> None:
        row = self._observe("丙库", "2026-11-04", "61")
        updated, message = self.env.run_action(
            row["id"], "忽略波动", {"忽略原因": "开门作业瞬时波动", "操作人": "李值班"})
        self.assertEqual(updated["忽略原因"], "开门作业瞬时波动")
        before = len(self._orders("丙库"))
        env_risk.refresh_environment_orders(create_new=True, zones=["丙库"])
        self.assertEqual(len(self._orders("丙库")), before)

        # 登记时就带忽略原因的观测只归档
        self._observe("丁库", "2026-11-04", "62", 忽略原因="瞬时波动")
        self.assertEqual(self._orders("丁库"), [])

    def test_late_retest_and_next_episode(self) -> None:
        first = self._observe("甲库", "2026-11-01", "66")
        t1 = self.risk.trigger_from_environment(zone="甲库", observation_ids=[first["id"]])
        self.risk.run_action(t1["risk_id"], "确认措施",
                             {"确认人": "张值班", "防控措施": "开启除湿机"})

        # 迟到的正常复测
        self._observe("甲库", "2026-11-02", "52", 记录类型="复测")
        order = store.find("risk_control", t1["risk_id"])
        self.assertEqual(order["status"], "已解除")
        self.assertEqual(order["复测结论"], "恢复正常")
        self.assertEqual(order["历史确认人"], "张值班")
        self.assertIn(first["id"], order["历史覆盖观测"])

        # 下一轮高湿：新的可办事项
        second = self._observe("甲库", "2026-11-03", "70")
        actionable = [o for o in self._orders("甲库") if o["status"] != "已解除"]
        self.assertEqual(len(actionable), 1)
        self.assertNotEqual(actionable[0]["id"], t1["risk_id"])
        self.assertIn(second["id"], env_risk.covered_ids(actionable[0]))

        # 接班人继续确认
        updated, message = self.risk.run_action(
            actionable[0]["id"], "确认措施", {"确认人": "王接班", "防控措施": "继续除湿"})
        self.assertEqual(updated["历史确认人"], "王接班")

    def test_retest_registered_through_order(self) -> None:
        obs = self._observe("甲库", "2026-11-01", "66")
        t1 = self.risk.trigger_from_environment(zone="甲库", observation_ids=[obs["id"]])
        order, message = self.risk.run_action(
            t1["risk_id"], "登记复测", {"温度": "21", "湿度": "55",
                                        "监测日期": "2026-11-05", "操作人": "王接班"})
        self.assertEqual(order["复测结论"], "恢复正常")
        retest = store.find("environment", int(order["复测记录"]))
        self.assertEqual(retest["监测区域"], "甲库")
        self.assertEqual(retest["记录类型"], "复测")
        self.assertEqual(retest["复测结论"], "恢复正常")

        # 恢复后再次高湿仍可办理
        self._observe("甲库", "2026-11-06", "68")
        self.assertEqual(len([o for o in self._orders("甲库") if o["status"] != "已解除"]), 1)

    def test_ignore_through_order_keeps_history(self) -> None:
        obs = self._observe("甲库", "2026-11-01", "66")
        t1 = self.risk.trigger_from_environment(zone="甲库", observation_ids=[obs["id"]])
        order, message = self.risk.run_action(
            t1["risk_id"], "登记忽略原因", {"忽略原因": "短时开门", "操作人": "王接班"})
        self.assertEqual(order["status"], "已解除")
        self.assertEqual(order["忽略原因"], "短时开门")
        self.assertIn(obs["id"], order["历史覆盖观测"])

    def test_legacy_confirmed_order_is_reused(self) -> None:
        # 既有数据：已确认的措施单没有覆盖观测，但监测记录已关联它。
        legacy = {
            "id": 901, "防控对象": "甲库", "风险类型": "环境异常", "风险等级": "高",
            "防控措施": "既有除湿措施", "检查周期": "每天", "责任人": "老值班",
            "防控状态": "已落实", "备注说明": "历史确认", "status": "已落实",
            "pending": True, "abnormal": False, "确认人": "老值班",
        }
        store.rows("risk_control").append(legacy)
        row = self._observe("甲库", "2026-11-01", "66", 记录类型="例行监测", 关联办理单=901)
        result = self.risk.trigger_from_environment(zone="甲库", observation_ids=[row["id"]])
        self.assertEqual(result["risk_id"], 901)
        snap = self.risk.environment_order(901)
        self.assertEqual(snap["历史确认人"], "老值班")
        self.assertIn(row["id"], snap["历史覆盖观测"])
        self.assertEqual(snap["防控措施"], "既有除湿措施")


if __name__ == "__main__":
    unittest.main()

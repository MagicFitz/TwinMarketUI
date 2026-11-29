"""Formal-run Agent decision-time estimation from stored calibration results."""
import json
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from server.app.main import create_app
from server.process_manager import ProcessManager
from server.registry import RunRegistry
from server.services.calibration_estimate import estimate_dir
from server.tests.test_api_compat import create_fixture_settings
from server.tests.test_calibration_warmup import (
    API_KEY,
    POPULATION,
    RecordingRunner,
    install_population,
    worker_result,
)

TRADING_CALENDAR = """cal_date,is_open,pretrade_date
2023-06-15,open,2023-06-14
2023-06-16,open,2023-06-15
2023-06-17,closed,2023-06-16
2023-06-18,closed,2023-06-16
2023-06-19,open,2023-06-16
2023-06-20,open,2023-06-19
"""


class CalibrationEstimateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.settings = create_fixture_settings(self.root)
        self.database = self.root / "data" / "sys_1000.db"
        install_population(self.database, POPULATION)
        (self.root / "data" / "trading_days.csv").write_text(
            TRADING_CALENDAR, encoding="utf-8"
        )
        self.registry = RunRegistry(self.settings.registry_path)
        self.app = create_app(
            self.settings,
            registry=self.registry,
            manager=ProcessManager(self.registry, self.settings),
        )
        self.client = TestClient(self.app)
        self.folder = self.settings.runs_dir / "_benchmark" / "calibrations"
        self.save_model()

    def tearDown(self):
        self.temp.cleanup()

    # -- helpers -----------------------------------------------------------

    def save_model(self, **fields):
        payload = {
            "model_name": "qwen-plus",
            "base_url": "http://127.0.0.1:9/v1",
            "api_key": API_KEY,
        }
        payload.update(fields)
        response = self.client.put("/api/settings/models/language", json=payload)
        self.assertEqual(response.status_code, 200, response.text)

    def prepare(self):
        created = self.client.post(
            "/api/benchmark/calibrations",
            json={
                "formal_user_count": 40,
                "sample_count": 8,
                "sampling_rule": "user_id_prefix",
                "calibration_date": "2023-06-15",
            },
        )
        self.assertEqual(created.status_code, 201, created.text)
        calibration_id = created.json()["calibration_id"]
        self.app.state.calibration_warmup_service.runner = RecordingRunner(delay=0)
        warmup = self.client.post(
            f"/api/benchmark/calibrations/{calibration_id}/warmup",
            json={"agent_limit": 2},
        )
        self.assertEqual(warmup.status_code, 200, warmup.text)
        self.app.state.calibration_concurrent_service.runner = lambda spec: worker_result(
            spec["user_id"]
        )
        concurrent = self.client.post(
            f"/api/benchmark/calibrations/{calibration_id}/concurrent",
            json={"agent_count": 4, "levels": [2, 4]},
        )
        self.assertEqual(concurrent.status_code, 200, concurrent.text)
        return calibration_id

    def estimate(self, calibration_id, **params):
        response = self.client.get(
            f"/api/benchmark/calibrations/{calibration_id}/estimate", params=params
        )
        return response

    def formal_params(self, **overrides):
        params = {
            "formal_user_count": 40,
            "formal_max_workers": 4,
            "activate_prob": 0.5,
            "start_date": "2023-06-15",
            "end_date": "2023-06-20",
        }
        params.update(overrides)
        return params

    def stored(self, calibration_id):
        return json.loads(
            (self.folder / f"calibration_{calibration_id}.json").read_text(
                encoding="utf-8"
            )
        )

    def rewrite(self, calibration_id, record):
        (self.folder / f"calibration_{calibration_id}.json").write_text(
            json.dumps(record, ensure_ascii=False), encoding="utf-8"
        )

    # -- preconditions -----------------------------------------------------

    def test_missing_calibration_is_not_found(self):
        response = self.estimate("does-not-exist", **self.formal_params())
        self.assertEqual(response.status_code, 404)

    def test_calibration_without_successful_concurrent_stage_is_rejected(self):
        created = self.client.post(
            "/api/benchmark/calibrations",
            json={"formal_user_count": 40, "sample_count": 8},
        )
        calibration_id = created.json()["calibration_id"]
        response = self.estimate(calibration_id, **self.formal_params())
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("并发校准", response.json()["error"])

    def test_integrity_failure_is_rejected(self):
        calibration_id = self.prepare()
        record = self.stored(calibration_id)
        record["concurrent_calibration"]["concurrency_levels"][0]["agents"].pop()
        self.rewrite(calibration_id, record)

        response = self.estimate(calibration_id, **self.formal_params())
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("完整性校验未通过", response.json()["error"])

    def test_model_drift_is_rejected(self):
        calibration_id = self.prepare()
        self.save_model(model_name="qwen-max")
        response = self.estimate(calibration_id, **self.formal_params())
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("不一致", response.json()["error"])

    def test_explicit_parameters_are_required_without_run_id(self):
        calibration_id = self.prepare()
        response = self.estimate(calibration_id, formal_user_count=40)
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("缺少", response.json()["error"])

    def test_run_id_and_explicit_parameters_are_mutually_exclusive(self):
        calibration_id = self.prepare()
        response = self.estimate(
            calibration_id, run_id="some-run", **self.formal_params()
        )
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("run_id", response.json()["error"])

    def test_unknown_run_id_is_not_found(self):
        calibration_id = self.prepare()
        response = self.estimate(calibration_id, run_id="missing-run")
        self.assertEqual(response.status_code, 404)

    def test_run_id_reads_formal_configuration(self):
        calibration_id = self.prepare()
        run = self.registry.create(
            run_id="20231101-120000-abcd",
            name="估算用实验",
            description="",
            config={
                "user_count": 40,
                "max_workers": 4,
                "activate_prob": 1.0,
                "start_date": "2023-06-15",
                "end_date": "2023-06-20",
                "prob_of_technical": 0.3,
            },
            output_dir=self.settings.runs_dir / "20231101-120000-abcd",
        )
        response = self.estimate(calibration_id, run_id=run["run_id"])
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["formal_config"]["source"]["type"], "run")
        self.assertEqual(body["formal_config"]["user_count"], 40)
        self.assertEqual(body["formal_config"]["max_workers"], 4)
        self.assertTrue(body["decision_estimate"]["exact"])
        self.assertEqual(body["decision_estimate"]["expected_total_decisions"], 160.0)

    # -- decision counting -------------------------------------------------

    def test_decision_count_follows_the_formal_code(self):
        calibration_id = self.prepare()
        response = self.estimate(calibration_id, **self.formal_params())
        self.assertEqual(response.status_code, 200, response.text)
        decisions = response.json()["decision_estimate"]

        # 2023-06-15..2023-06-20 共 6 个日历日，其中 4 个交易日。
        self.assertEqual(decisions["calendar_days"], 6)
        self.assertEqual(decisions["trading_days"], 4)
        self.assertEqual(decisions["non_trading_days"], 2)
        self.assertEqual(decisions["trading_agent_days"], 160)
        self.assertEqual(decisions["non_trading_agent_days"], 80)
        self.assertEqual(decisions["daily_expected_decisions"], 20.0)
        self.assertEqual(decisions["expected_total_decisions"], 80.0)
        self.assertFalse(decisions["exact"])
        low, high = decisions["expected_range_95"]
        self.assertLess(low, 80.0)
        self.assertGreater(high, 80.0)
        # 非交易日已激活 Agent 不计入决策数，但单独报告。
        self.assertEqual(decisions["activated_non_trading_runs"], 40.0)
        self.assertIn("交易日", decisions["counting_basis"]["decision"])

    def test_certainty_when_activation_is_deterministic(self):
        calibration_id = self.prepare()
        response = self.estimate(
            calibration_id, **self.formal_params(activate_prob=1.0)
        )
        self.assertEqual(response.status_code, 200, response.text)
        decisions = response.json()["decision_estimate"]
        self.assertEqual(decisions["expected_total_decisions"], 160.0)
        self.assertTrue(decisions["exact"])
        self.assertIsNone(decisions["expected_range_95"])

    def test_non_trading_days_are_not_counted_as_decisions(self):
        calibration_id = self.prepare()
        single_weekend = self.estimate(
            calibration_id,
            **self.formal_params(
                activate_prob=1.0, start_date="2023-06-17", end_date="2023-06-18"
            ),
        )
        self.assertEqual(single_weekend.status_code, 200, single_weekend.text)
        decisions = single_weekend.json()["decision_estimate"]
        self.assertEqual(decisions["trading_days"], 0)
        self.assertEqual(decisions["expected_total_decisions"], 0.0)
        self.assertEqual(decisions["activated_non_trading_runs"], 80.0)

    # -- throughput and duration ------------------------------------------

    def test_duration_uses_the_matching_concurrency_level(self):
        calibration_id = self.prepare()
        record = self.stored(calibration_id)
        level_four = record["concurrent_calibration"]["concurrency_levels"][1]
        throughput = level_four["successful_throughput"]

        response = self.estimate(calibration_id, **self.formal_params())
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        duration = body["duration_estimate"]
        self.assertTrue(duration["concurrency_matched"])
        self.assertEqual(duration["concurrency_level_used"], 4)
        self.assertEqual(duration["throughput_used"], throughput)
        self.assertAlmostEqual(
            duration["estimated_seconds"],
            round(80.0 / throughput, 2),
            places=2,
        )
        self.assertEqual(body["reliability"]["level"], "medium")
        self.assertTrue(body["reliability"]["comparable"])

    def test_concurrency_mismatch_is_marked_unreliable(self):
        calibration_id = self.prepare()
        response = self.estimate(
            calibration_id, **self.formal_params(formal_max_workers=3)
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertIsNone(body["duration_estimate"]["estimated_seconds"])
        self.assertIsNone(body["duration_estimate"]["estimated_hours"])
        self.assertEqual(body["reliability"]["level"], "unreliable")
        self.assertFalse(body["reliability"]["comparable"])
        self.assertEqual(
            [item["concurrency_level"] for item in body["comparison_by_level"]], [2, 4]
        )
        for item in body["comparison_by_level"]:
            self.assertFalse(item["comparable_with_formal"])
            self.assertIsNotNone(item["estimated_seconds"])
            self.assertIn("不能直接套用", item["note"])

    def test_missing_throughput_is_not_zero_filled(self):
        calibration_id = self.prepare()
        record = self.stored(calibration_id)
        for level in record["concurrent_calibration"]["concurrency_levels"]:
            if level["concurrency_level"] == 4:
                level["successful_throughput"] = None
        # 去掉 summary 中的对应点，避免与梯度不一致而先触发完整性错误。
        record["concurrent_calibration"]["summary"]["throughput_by_level"] = [
            point
            for point in record["concurrent_calibration"]["summary"]["throughput_by_level"]
            if point["concurrency_level"] != 4
        ]
        self.rewrite(calibration_id, record)

        response = self.estimate(calibration_id, **self.formal_params())
        # 完整性检查会因吞吐量缺失/不一致而拒绝，而不是补 0。
        self.assertEqual(response.status_code, 422, response.text)

    # -- read-only behaviour ----------------------------------------------

    def test_estimation_never_runs_agents_and_never_rewrites_records(self):
        calibration_id = self.prepare()
        calls = []

        def forbidden(spec):
            calls.append(spec)
            raise AssertionError("估算不应执行 Agent")

        self.app.state.calibration_concurrent_service.runner = forbidden
        self.app.state.calibration_warmup_service.runner = forbidden
        before = (self.folder / f"calibration_{calibration_id}.json").read_text(
            encoding="utf-8"
        )
        response = self.estimate(calibration_id, **self.formal_params())
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(calls, [])
        after = (self.folder / f"calibration_{calibration_id}.json").read_text(
            encoding="utf-8"
        )
        self.assertEqual(before, after)
        self.assertNotIn(API_KEY, response.text)

    def test_estimation_is_repeatable_and_persistable(self):
        calibration_id = self.prepare()
        params = self.formal_params()

        first = self.estimate(calibration_id, **params)
        second = self.estimate(calibration_id, **params)
        self.assertEqual(first.status_code, 200)
        first_body = first.json()
        second_body = second.json()
        # 除计算时间外，重复计算必须完全一致。
        first_body.pop("created_at")
        second_body.pop("created_at")
        self.assertEqual(first_body, second_body)
        self.assertFalse(first.json()["persisted"])
        self.assertFalse(estimate_dir(self.settings).exists())

        saved = self.client.post(
            f"/api/benchmark/calibrations/{calibration_id}/estimate", json=params
        )
        self.assertEqual(saved.status_code, 200, saved.text)
        body = saved.json()
        self.assertTrue(body["persisted"])
        self.assertTrue(Path(body["persisted_path"]).is_file())
        self.assertEqual(body["estimate_id"], first.json()["estimate_id"])

        again = self.client.post(
            f"/api/benchmark/calibrations/{calibration_id}/estimate", json=params
        )
        self.assertEqual(again.json()["estimate_id"], body["estimate_id"])
        files = list(estimate_dir(self.settings).glob("*.json"))
        self.assertEqual(len(files), 1)

        listed = self.client.get(
            f"/api/benchmark/calibrations/{calibration_id}/estimates"
        )
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(len(listed.json()["estimates"]), 1)
        self.assertEqual(
            listed.json()["estimates"][0]["estimate_id"], body["estimate_id"]
        )
        # 估算文件不进入校准记录，历史结果保持不变。
        record = self.stored(calibration_id)
        self.assertNotIn("estimate", record)
        self.assertNotIn(API_KEY, json.dumps(body, ensure_ascii=False))

    def test_boundaries_and_exclusions_are_reported(self):
        calibration_id = self.prepare()
        body = self.estimate(calibration_id, **self.formal_params()).json()
        self.assertEqual(body["path_coverage"]["calibration_profile"]["force_activate"], True)
        self.assertFalse(body["path_coverage"]["calibration_profile"]["news_enabled"])
        self.assertTrue(body["path_coverage"]["formal_differences"])
        self.assertTrue(body["excluded_costs"])
        self.assertIn("不是完整仿真运行时间", body["notes"][0])
        self.assertEqual(body["calibration"]["concurrent"]["status"], "succeeded")


if __name__ == "__main__":
    unittest.main()

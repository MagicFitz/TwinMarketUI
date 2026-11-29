"""Read-only calibration results: incremental persistence and integrity checks."""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from server.app.main import create_app
from server.process_manager import ProcessManager
from server.registry import RunRegistry
from server.services.calibration_concurrent import agent_result_dir
from server.tests.test_api_compat import create_fixture_settings
from server.tests.test_calibration_warmup import (
    API_KEY,
    POPULATION,
    RecordingRunner,
    install_population,
    worker_result,
)


def make_runner(delay=0.0, failures=()):
    def runner(spec):
        if delay:
            time.sleep(delay)
        if spec["user_id"] in failures:
            raise RuntimeError(f"模型连接失败：{API_KEY} invalid")
        return worker_result(spec["user_id"])

    return runner


class CalibrationResultTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.settings = create_fixture_settings(self.root)
        self.database = self.root / "data" / "sys_1000.db"
        install_population(self.database, POPULATION)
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

    def create_calibration(self, **payload):
        body = {
            "formal_user_count": 40,
            "sample_count": 8,
            "sampling_rule": "user_id_prefix",
            "calibration_date": "2023-06-15",
        }
        body.update(payload)
        response = self.client.post("/api/benchmark/calibrations", json=body)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def prepare(self, **payload):
        created = self.create_calibration()
        self.app.state.calibration_warmup_service.runner = RecordingRunner(delay=0)
        response = self.client.post(
            f"/api/benchmark/calibrations/{created['calibration_id']}/warmup",
            json={"agent_limit": 2},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return created["calibration_id"], created

    def install_runner(self, runner):
        self.app.state.calibration_concurrent_service.runner = runner

    def run_concurrent(self, calibration_id, **payload):
        response = self.client.post(
            f"/api/benchmark/calibrations/{calibration_id}/concurrent",
            json=payload or None,
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def stored(self, calibration_id):
        return json.loads(
            (self.folder / f"calibration_{calibration_id}.json").read_text(
                encoding="utf-8"
            )
        )

    def rewrite(self, calibration_id, record):
        path = self.folder / f"calibration_{calibration_id}.json"
        path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")

    def results(self, calibration_id):
        response = self.client.get(
            f"/api/benchmark/calibrations/{calibration_id}/results"
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def integrity(self, calibration_id):
        response = self.client.get(
            f"/api/benchmark/calibrations/{calibration_id}/integrity"
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    @staticmethod
    def codes(report):
        return [item["code"] for item in report["errors"]]

    # -- incremental persistence ------------------------------------------

    def test_agent_is_persisted_before_the_level_finishes(self):
        calibration_id, created = self.prepare()
        second_started = threading.Event()
        release = threading.Event()
        calls = []

        def runner(spec):
            calls.append(spec["user_id"])
            if len(calls) == 2:
                # 等到第一个 Agent 已落盘再阻塞，确保断言看到的是增量持久化结果。
                deadline = time.time() + 10
                while time.time() < deadline:
                    level = self.stored(calibration_id)["concurrent_calibration"][
                        "concurrency_levels"
                    ][0]
                    if level["executed_agents"] >= 1:
                        break
                    time.sleep(0.01)
                second_started.set()
                release.wait(timeout=10)
            return worker_result(spec["user_id"])

        self.install_runner(runner)
        service = self.app.state.calibration_concurrent_service
        errors = []

        def run():
            try:
                service.run(calibration_id, agent_count=2, levels=[1])
            except Exception as error:  # pragma: no cover - 仅用于失败诊断
                errors.append(error)

        thread = threading.Thread(target=run)
        thread.start()
        try:
            self.assertTrue(second_started.wait(timeout=10))
            stored = self.stored(calibration_id)
            level = stored["concurrent_calibration"]["concurrency_levels"][0]
            self.assertEqual(level["status"], "running")
            self.assertFalse(level["complete"])
            self.assertEqual(level["executed_agents"], 1)
            self.assertEqual(level["success_agents"], 1)
            self.assertEqual(len(level["agents"]), 1)
            self.assertEqual(level["agents"][0]["user_id"], created["sample"]["user_ids"][2])
            result_file = (
                agent_result_dir(self.settings, calibration_id)
                / f"level1_{level['agents'][0]['user_id']}.json"
            )
            self.assertTrue(result_file.is_file())
        finally:
            release.set()
            thread.join(timeout=15)
        self.assertEqual(errors, [])
        self.assertEqual(self.stored(calibration_id)["status"], "succeeded")

    def test_interrupted_level_keeps_finished_agents_and_is_not_successful(self):
        calibration_id, created = self.prepare()
        calls = []

        def runner(spec):
            calls.append(spec["user_id"])
            if len(calls) == 2:
                raise KeyboardInterrupt("模拟进程被中断")
            return worker_result(spec["user_id"])

        self.install_runner(runner)
        service = self.app.state.calibration_concurrent_service
        with self.assertRaises(KeyboardInterrupt):
            service.run(calibration_id, agent_count=2, levels=[1])

        stored = self.stored(calibration_id)
        concurrent = stored["concurrent_calibration"]
        self.assertEqual(stored["status"], "running")
        self.assertEqual(concurrent["status"], "running")
        level = concurrent["concurrency_levels"][0]
        self.assertFalse(level["complete"])
        self.assertEqual(level["executed_agents"], 1)
        self.assertEqual(level["success_agents"], 1)
        self.assertEqual(len(level["agents"]), 1)
        self.assertNotEqual(level["agents"][0]["user_id"], created["sample"]["user_ids"][3])

        # 读取端必须把中断结果标记为无效，而不是当作有效校准数据。
        report = self.integrity(calibration_id)
        self.assertFalse(report["valid"])
        self.assertIn("concurrent_running", self.codes(report))
        self.assertIn("level_incomplete", self.codes(report))

        # 已完成的 Agent 结果文件仍在。
        self.assertTrue(
            any(agent_result_dir(self.settings, calibration_id).glob("*.json"))
        )

    def test_retry_keeps_the_previous_attempt(self):
        calibration_id, created = self.prepare()
        target = created["sample"]["user_ids"][2]
        self.install_runner(make_runner(failures={target}))
        first = self.run_concurrent(calibration_id)
        self.assertEqual(first["concurrent_calibration"]["status"], "failed")
        first_agents = first["concurrent_calibration"]["concurrency_levels"][0]["agents"]

        self.install_runner(make_runner())
        second = self.run_concurrent(calibration_id)
        self.assertEqual(second["status"], "succeeded")
        self.assertEqual(second["concurrent_calibration"]["attempt"], 2)
        history = second["concurrent_calibration_history"]
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["status"], "failed")
        self.assertEqual(
            history[0]["concurrency_levels"][0]["agents"], first_agents
        )
        self.assertEqual(second["warmup"], first["warmup"])
        self.assertEqual(second["sample"], first["sample"])

    # -- read-only behaviour ----------------------------------------------

    def test_reading_results_never_runs_an_agent_or_model(self):
        calibration_id, _ = self.prepare()
        self.install_runner(make_runner())
        self.run_concurrent(calibration_id)

        calls = []

        def forbidden(spec):
            calls.append(spec)
            raise AssertionError("读取结果不应执行 Agent")

        self.install_runner(forbidden)
        before = (self.folder / f"calibration_{calibration_id}.json").read_text(
            encoding="utf-8"
        )
        result = self.results(calibration_id)
        integrity = self.integrity(calibration_id)
        self.assertEqual(calls, [])
        self.assertTrue(result["read_only"])
        self.assertIn("不会重新抽样", result["note"])
        self.assertTrue(integrity["valid"])
        after = (self.folder / f"calibration_{calibration_id}.json").read_text(
            encoding="utf-8"
        )
        self.assertEqual(before, after)

    def test_results_view_exposes_all_sections(self):
        calibration_id, created = self.prepare()
        self.install_runner(make_runner())
        self.run_concurrent(calibration_id)
        result = self.results(calibration_id)

        self.assertEqual(result["config"]["sample_count"], 8)
        self.assertEqual(result["sample"]["user_ids"], created["sample"]["user_ids"])
        self.assertTrue(result["sample"]["strata"])
        self.assertEqual(result["warmup"]["success_count"], 2)
        self.assertEqual(len(result["concurrent_calibration"]["concurrency_levels"]), 2)
        self.assertEqual(
            [level["concurrency_level"] for level in result["concurrent_calibration"]["concurrency_levels"]],
            [2, 4],
        )
        for level in result["concurrent_calibration"]["concurrency_levels"]:
            self.assertEqual(len(level["agents"]), 4)
            for agent in level["agents"]:
                self.assertIn("duration_ms", agent)
                self.assertIn("llm_call_count", agent)
        self.assertEqual(result["attempts"]["warmup_current"]["attempt"], 1)
        self.assertEqual(result["attempts"]["concurrent_current"]["attempt"], 1)
        self.assertEqual(result["integrity"]["counts"]["concurrent_agents"], 8)
        self.assertEqual(result["integrity"]["counts"]["agent_result_files"], 8)
        self.assertEqual(result["artifacts"]["agent_result_files"], 8)

    def test_missing_calibration_is_not_found(self):
        for suffix in ("results", "integrity"):
            with self.subTest(suffix=suffix):
                response = self.client.get(
                    f"/api/benchmark/calibrations/does-not-exist/{suffix}"
                )
                self.assertEqual(response.status_code, 404)

    def test_warmup_only_record_is_reported_as_missing_concurrent(self):
        calibration_id, _ = self.prepare()
        report = self.integrity(calibration_id)
        self.assertTrue(report["valid"])
        self.assertEqual(report["sections"]["concurrent"], None)
        self.assertIn(
            "concurrent_missing", [item["code"] for item in report["warnings"]]
        )

    # -- integrity defects -------------------------------------------------

    def _good_run(self, **plan):
        calibration_id, created = self.prepare()
        self.install_runner(make_runner())
        self.run_concurrent(calibration_id, **plan)
        return calibration_id, created

    def test_integrity_detects_count_and_throughput_tampering(self):
        calibration_id, _ = self._good_run()
        original = self.stored(calibration_id)

        def level_zero(record):
            return record["concurrent_calibration"]["concurrency_levels"][0]

        cases = {
            "level_success_agents_mismatch": lambda record: level_zero(record).__setitem__(
                "success_agents", 3
            ),
            "level_executed_mismatch": lambda record: level_zero(record).__setitem__(
                "executed_agents", 3
            ),
            "throughput_mismatch": lambda record: level_zero(record).__setitem__(
                "successful_throughput", 99.0
            ),
            "level_agent_duplicate": lambda record: level_zero(record)["agents"].append(
                dict(level_zero(record)["agents"][0])
            ),
            "summary_success_mismatch": lambda record: record["concurrent_calibration"][
                "summary"
            ].__setitem__("total_success_agents", 1),
            "summary_concurrency_mismatch": lambda record: record[
                "concurrent_calibration"
            ]["summary"].__setitem__(
                "max_actual_concurrency",
                record["concurrent_calibration"]["summary"]["max_actual_concurrency"] + 5,
            ),
        }
        for code, mutate in cases.items():
            with self.subTest(code=code):
                record = json.loads(json.dumps(original))
                mutate(record)
                self.rewrite(calibration_id, record)
                report = self.integrity(calibration_id)
                self.assertFalse(report["valid"])
                self.assertIn(code, self.codes(report))

    def test_integrity_detects_missing_agents_and_files(self):
        calibration_id, _ = self._good_run()
        original = self.stored(calibration_id)
        level = original["concurrent_calibration"]["concurrency_levels"][0]
        removed = level["agents"][0]["user_id"]
        result_file = agent_result_dir(self.settings, calibration_id) / (
            f"level2_{removed}.json"
        )
        backup = result_file.read_text(encoding="utf-8")

        record = json.loads(json.dumps(original))
        del record["concurrent_calibration"]["concurrency_levels"][0]["agents"][0]
        self.rewrite(calibration_id, record)
        report = self.integrity(calibration_id)
        self.assertIn("level_agents_incomplete", self.codes(report))
        self.assertIn("level_executed_mismatch", self.codes(report))
        # 结果文件仍存在，但已不再被记录引用。
        self.assertIn(
            "agent_result_orphan", [item["code"] for item in report["warnings"]]
        )

        # 未完成/缺失的 Agent 不得被顺带算成成功。
        self.assertEqual(
            report["sections"]["concurrent"], "succeeded"
        )
        self.assertFalse(report["valid"])

        self.rewrite(calibration_id, original)
        result_file.write_text("{broken", encoding="utf-8")
        report = self.integrity(calibration_id)
        self.assertIn("agent_result_unreadable", self.codes(report))

        stored = json.loads(backup)
        stored["user_id"] = "somebody-else"
        result_file.write_text(json.dumps(stored), encoding="utf-8")
        report = self.integrity(calibration_id)
        self.assertIn("agent_result_mismatch", self.codes(report))

        result_file.unlink()
        report = self.integrity(calibration_id)
        self.assertIn("agent_result_missing", self.codes(report))
        result_file.write_text(backup, encoding="utf-8")
        self.assertTrue(self.integrity(calibration_id)["valid"])

    def test_integrity_detects_fingerprint_drift_and_running_state(self):
        calibration_id, _ = self._good_run()
        original = self.stored(calibration_id)

        record = json.loads(json.dumps(original))
        record["concurrent_calibration"]["model_fingerprint"] = "drifted"
        self.rewrite(calibration_id, record)
        self.assertIn(
            "concurrent_model_fingerprint_mismatch",
            self.codes(self.integrity(calibration_id)),
        )

        record = json.loads(json.dumps(original))
        record["concurrent_calibration"]["status"] = "running"
        record["concurrent_calibration"]["concurrency_levels"][0]["status"] = "running"
        record["concurrent_calibration"]["concurrency_levels"][0]["complete"] = False
        self.rewrite(calibration_id, record)
        codes = self.codes(self.integrity(calibration_id))
        self.assertIn("concurrent_running", codes)
        self.assertIn("level_incomplete", codes)

    def test_tokens_are_never_fabricated_as_zero(self):
        calibration_id, created = self.prepare()
        self.install_runner(
            lambda spec: worker_result(
                spec["user_id"],
                prompt_tokens=None,
                completion_tokens=None,
                total_tokens=None,
                tokens_complete=False,
            )
        )
        record = self.run_concurrent(calibration_id, agent_count=2, levels=[1])
        level = record["concurrent_calibration"]["concurrency_levels"][0]
        self.assertIsNone(level["total_prompt_tokens"])
        self.assertIsNone(level["total_tokens"])
        self.assertTrue(self.integrity(calibration_id)["valid"])

        tampered = json.loads(json.dumps(self.stored(calibration_id)))
        tampered["concurrent_calibration"]["concurrency_levels"][0][
            "total_tokens"
        ] = 0
        self.rewrite(calibration_id, tampered)
        self.assertIn(
            "total_tokens_fabricated", self.codes(self.integrity(calibration_id))
        )

    def test_api_key_never_appears_in_results(self):
        calibration_id, _ = self._good_run()
        responses = [
            self.client.get(f"/api/benchmark/calibrations/{calibration_id}/results"),
            self.client.get(f"/api/benchmark/calibrations/{calibration_id}/integrity"),
        ]
        file_text = (self.folder / f"calibration_{calibration_id}.json").read_text(
            encoding="utf-8"
        )
        artifacts = agent_result_dir(self.settings, calibration_id)
        file_text += "".join(path.read_text(encoding="utf-8") for path in artifacts.glob("*.json"))
        for response in responses:
            self.assertNotIn(API_KEY, response.text)
        self.assertNotIn(API_KEY, file_text)

    def test_original_sections_survive_reads(self):
        calibration_id, created = self._good_run()
        before = self.stored(calibration_id)
        self.results(calibration_id)
        self.integrity(calibration_id)
        after = self.stored(calibration_id)
        for key in ("config", "model", "population", "sample", "warmup", "formal_baseline"):
            self.assertEqual(after[key], before[key], key)
        self.assertEqual(after["sample"]["user_ids"], created["sample"]["user_ids"])


if __name__ == "__main__":
    unittest.main()

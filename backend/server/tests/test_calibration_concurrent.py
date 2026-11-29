"""Controlled concurrent calibration: guards, real concurrency, throughput."""
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from benchmark.calibration_store import CalibrationStore
from server.app.main import create_app
from server.process_manager import ProcessManager
from server.registry import RunRegistry
from server.tests.test_api_compat import create_fixture_settings
from server.tests.test_calibration_warmup import (
    API_KEY,
    POPULATION,
    RecordingRunner,
    install_population,
    worker_result,
)


class LevelRunner:
    """Fake worker that tracks per-level parallelism and failures."""

    def __init__(self, delay=0.05, failures=(), tokens=True, timeout_ids=(), tamper=None):
        self.delay = delay
        self.failures = set(failures)
        self.timeout_ids = set(timeout_ids)
        self.tokens = tokens
        self.tamper = tamper
        self.calls = []
        self._guard = threading.Lock()
        self.active = 0
        self.max_active = 0
        self.level_active = {}
        self.level_max = {}

    def __call__(self, spec):
        level = int(spec["concurrency_level"])
        user_id = spec["user_id"]
        with self._guard:
            self.calls.append((level, user_id))
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            self.level_active[level] = self.level_active.get(level, 0) + 1
            self.level_max[level] = max(
                self.level_max.get(level, 0), self.level_active[level]
            )
        try:
            time.sleep(self.delay)
            if self.tamper is not None:
                self.tamper()
            if user_id in self.timeout_ids:
                raise TimeoutError("Request timed out after 120s")
            if user_id in self.failures:
                raise RuntimeError(f"模型连接失败：{API_KEY} invalid")
            if not self.tokens:
                return worker_result(
                    user_id,
                    prompt_tokens=None,
                    completion_tokens=None,
                    total_tokens=None,
                    tokens_complete=False,
                )
            return worker_result(user_id)
        finally:
            with self._guard:
                self.active -= 1
                self.level_active[level] -= 1


class CalibrationConcurrentTests(unittest.TestCase):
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

    def prepare_warmup(self, calibration_id, runner=None):
        self.app.state.calibration_warmup_service.runner = (
            runner or RecordingRunner(delay=0)
        )
        response = self.client.post(
            f"/api/benchmark/calibrations/{calibration_id}/warmup",
            json={"agent_limit": 2},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def prepare(self, **payload):
        created = self.create_calibration(**payload)
        warmed = self.prepare_warmup(created["calibration_id"])
        return created, warmed

    def install_runner(self, runner):
        self.app.state.calibration_concurrent_service.runner = runner

    def post_concurrent(self, calibration_id, **payload):
        return self.client.post(
            f"/api/benchmark/calibrations/{calibration_id}/concurrent",
            json=payload or None,
        )

    def stored(self, calibration_id):
        path = self.folder / f"calibration_{calibration_id}.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def write_stored(self, calibration_id, mutate):
        record = self.stored(calibration_id)
        mutate(record)
        path = self.folder / f"calibration_{calibration_id}.json"
        path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")

    def batch_of(self, record):
        return record["concurrent_calibration"]["batch_user_ids"]

    # -- preflight ---------------------------------------------------------

    def test_missing_calibration_is_not_found(self):
        response = self.post_concurrent("does-not-exist")
        self.assertEqual(response.status_code, 404)
        payload = response.json()
        self.assertIn(
            "找不到校准任务", payload.get("error") or payload.get("detail") or ""
        )

    def test_warmup_must_succeed_first(self):
        created = self.create_calibration()
        response = self.post_concurrent(created["calibration_id"])
        self.assertEqual(response.status_code, 409, response.text)
        self.assertIn("预热", response.json()["error"])
        self.assertIsNone(
            self.stored(created["calibration_id"]).get("concurrent_calibration")
        )

    def test_model_drift_is_rejected(self):
        created, _ = self.prepare()
        self.save_model(model_name="qwen-max")
        response = self.post_concurrent(created["calibration_id"])
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("不一致", response.json()["error"])

    def test_broken_sample_list_is_rejected(self):
        created, _ = self.prepare()
        calibration_id = created["calibration_id"]
        original = self.stored(calibration_id)
        cases = [
            lambda record: record["sample"].__setitem__("user_ids", None),
            lambda record: record["sample"].__setitem__("user_ids", ["u03", "u03"]),
            lambda record: record["sample"].__setitem__("selected_count", 99),
        ]
        for mutate in cases:
            with self.subTest(mutate=mutate):
                path = self.folder / f"calibration_{calibration_id}.json"
                path.write_text(json.dumps(original, ensure_ascii=False), encoding="utf-8")
                self.write_stored(calibration_id, mutate)
                response = self.post_concurrent(calibration_id)
                self.assertEqual(response.status_code, 422, response.text)

    def test_insufficient_remaining_sample_is_rejected(self):
        # 8 个样本、预热 2 个 → 只剩 6；要求 sample_count=5 时只剩 3，不足 4 个。
        created = self.create_calibration(sample_count=5)
        self.prepare_warmup(created["calibration_id"])
        response = self.post_concurrent(created["calibration_id"])
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("不足", response.json()["error"])
        self.assertIsNone(
            self.stored(created["calibration_id"]).get("concurrent_calibration")
        )

    def test_level_above_agent_count_is_rejected(self):
        created, _ = self.prepare()
        response = self.post_concurrent(
            created["calibration_id"], agent_count=2, levels=[2, 4]
        )
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("超过 agent_count", response.json()["error"])

        too_many = self.post_concurrent(created["calibration_id"], agent_count=10)
        self.assertEqual(too_many.status_code, 422, too_many.text)

    # -- execution ---------------------------------------------------------

    def test_levels_share_the_same_agents_and_exclude_warmup(self):
        created, warmed = self.prepare()
        calibration_id = created["calibration_id"]
        runner = LevelRunner(delay=0)
        self.install_runner(runner)
        response = self.post_concurrent(calibration_id)
        self.assertEqual(response.status_code, 200, response.text)

        concurrent = response.json()["concurrent_calibration"]
        warmup_ids = [agent["user_id"] for agent in warmed["warmup"]["agents"]]
        self.assertEqual(concurrent["excluded_warmup_user_ids"], warmup_ids)
        self.assertTrue(set(warmup_ids).isdisjoint(concurrent["batch_user_ids"]))
        self.assertEqual(concurrent["batch_user_ids"], created["sample"]["user_ids"][2:6])
        self.assertEqual(len(concurrent["batch_user_ids"]), 4)

        for level in concurrent["concurrency_levels"]:
            self.assertEqual(
                [agent["user_id"] for agent in level["agents"]],
                concurrent["batch_user_ids"],
            )

    def test_true_concurrency_and_actual_overlap(self):
        created, _ = self.prepare()
        runner = LevelRunner(delay=0.15)
        self.install_runner(runner)
        response = self.post_concurrent(created["calibration_id"])
        self.assertEqual(response.status_code, 200, response.text)
        levels = response.json()["concurrent_calibration"]["concurrency_levels"]

        self.assertEqual([item["concurrency_level"] for item in levels], [2, 4])
        self.assertEqual(runner.level_max, {2: 2, 4: 4})
        for level in levels:
            self.assertEqual(level["max_actual_concurrency"], level["concurrency_level"])
            self.assertTrue(level["concurrency_match"])
            self.assertEqual(level["success_agents"], 4)
            self.assertEqual(level["executed_agents"], 4)
            self.assertEqual(level["failed_agents"], 0)
            self.assertTrue(level["p90_available"])
            self.assertGreater(level["successful_throughput"], 0)
        self.assertEqual(levels[0]["waves"], 2)
        self.assertEqual(levels[1]["waves"], 1)
        # 并发 2 时第二波必须排队，并发 4 时不应有人排队。
        self.assertGreaterEqual(levels[0]["queued_agents"], 2)
        self.assertLessEqual(levels[1]["queued_agents"], 1)
        self.assertGreater(levels[0]["max_queue_wait_ms"], 0)

    def test_throughput_and_wall_clock_are_self_consistent(self):
        created, _ = self.prepare()
        self.install_runner(LevelRunner(delay=0.05))
        response = self.post_concurrent(created["calibration_id"])
        self.assertEqual(response.status_code, 200, response.text)
        for level in response.json()["concurrent_calibration"]["concurrency_levels"]:
            expected = round(
                level["success_agents"] / (level["total_wall_time_ms"] / 1000), 4
            )
            self.assertAlmostEqual(level["successful_throughput"], expected, places=3)
            self.assertGreaterEqual(level["total_wall_time_ms"], 0)
            self.assertGreaterEqual(level["dispatch_ms"], 0)
            self.assertGreaterEqual(level["total_overhead_ms"], 0)

        summary = response.json()["concurrent_calibration"]["summary"]
        self.assertEqual(
            [point["concurrency_level"] for point in summary["throughput_by_level"]],
            [2, 4],
        )
        self.assertIsNotNone(summary["throughput_gain_pct"])

    def test_failure_is_counted_and_does_not_lose_other_results(self):
        created, _ = self.prepare()
        target = created["sample"]["user_ids"][2]
        self.install_runner(LevelRunner(delay=0, failures={target}))
        response = self.post_concurrent(created["calibration_id"])
        self.assertEqual(response.status_code, 200, response.text)
        record = response.json()
        concurrent = record["concurrent_calibration"]

        self.assertEqual(record["status"], "failed")
        self.assertEqual(concurrent["status"], "failed")
        self.assertEqual(len(concurrent["concurrency_levels"]), 2)
        for level in concurrent["concurrency_levels"]:
            self.assertEqual(level["success_agents"], 3)
            self.assertEqual(level["failed_agents"], 1)
            self.assertEqual(level["executed_agents"], 4)
            failed = [item for item in level["agents"] if not item["success"]]
            self.assertEqual(len(failed), 1)
            self.assertEqual(failed[0]["error_type"], "RuntimeError")
            self.assertIn("***", failed[0]["error_message"])
            self.assertNotIn(API_KEY, json.dumps(record, ensure_ascii=False))
        self.assertEqual(
            concurrent["summary"]["total_success_agents"],
            sum(level["success_agents"] for level in concurrent["concurrency_levels"]),
        )

    def test_timeout_is_flagged(self):
        created, _ = self.prepare()
        target = created["sample"]["user_ids"][2]
        self.install_runner(LevelRunner(delay=0, timeout_ids={target}))
        response = self.post_concurrent(created["calibration_id"])
        self.assertEqual(response.status_code, 200, response.text)
        for level in response.json()["concurrent_calibration"]["concurrency_levels"]:
            self.assertEqual(level["timeout_agents"], 1)
            timed_out = [item for item in level["agents"] if item["timeout"]]
            self.assertEqual(len(timed_out), 1)
            self.assertEqual(timed_out[0]["user_id"], target)

    def test_tokens_stay_null_when_unavailable(self):
        created, _ = self.prepare()
        self.install_runner(LevelRunner(delay=0, tokens=False))
        response = self.post_concurrent(created["calibration_id"])
        self.assertEqual(response.status_code, 200, response.text)
        for level in response.json()["concurrent_calibration"]["concurrency_levels"]:
            self.assertIsNone(level["total_prompt_tokens"])
            self.assertIsNone(level["total_completion_tokens"])
            self.assertIsNone(level["total_tokens"])
            self.assertEqual(level["total_llm_calls"], 12)
            for agent in level["agents"]:
                self.assertIsNone(agent["prompt_tokens"])
                self.assertNotEqual(agent["prompt_tokens"], 0)

    def test_high_failure_rate_stops_higher_levels(self):
        created, _ = self.prepare()
        batch = created["sample"]["user_ids"][2:6]
        self.install_runner(LevelRunner(delay=0, failures=set(batch[:2])))
        response = self.post_concurrent(created["calibration_id"])
        self.assertEqual(response.status_code, 200, response.text)
        concurrent = response.json()["concurrent_calibration"]
        self.assertTrue(concurrent["stopped_early"])
        self.assertEqual(
            [level["concurrency_level"] for level in concurrent["concurrency_levels"]],
            [2],
        )
        self.assertEqual(concurrent["error"]["type"], "HighFailureRate")
        self.assertIn("已停止更高并发", concurrent["error"]["message"])

    def test_source_database_tampering_is_detected(self):
        created, _ = self.prepare()

        def tamper():
            with sqlite3.connect(self.database) as connection:
                connection.execute("INSERT INTO Strategy VALUES(?, ?)", ("u03", "技术面"))

        self.install_runner(LevelRunner(delay=0, tamper=tamper))
        response = self.post_concurrent(
            created["calibration_id"], agent_count=1, levels=[1]
        )
        self.assertEqual(response.status_code, 200, response.text)
        concurrent = response.json()["concurrent_calibration"]
        self.assertFalse(concurrent["source_db_unchanged"])
        self.assertEqual(concurrent["status"], "failed")
        self.assertIn("源数据库", concurrent["error"]["message"])

    # -- state machine -----------------------------------------------------

    def test_success_is_not_silently_rerun_and_history_is_kept(self):
        created, warmed = self.prepare()
        calibration_id = created["calibration_id"]
        self.install_runner(LevelRunner(delay=0))
        self.assertEqual(self.post_concurrent(calibration_id).status_code, 200)
        first = self.stored(calibration_id)

        blocked = self.post_concurrent(calibration_id)
        self.assertEqual(blocked.status_code, 409, blocked.text)
        self.assertEqual(
            self.stored(calibration_id)["concurrent_calibration"]["attempt"], 1
        )

        forced = self.post_concurrent(calibration_id, force=True)
        self.assertEqual(forced.status_code, 200, forced.text)
        record = forced.json()
        self.assertEqual(record["concurrent_calibration"]["attempt"], 2)
        self.assertEqual(len(record["concurrent_calibration_history"]), 1)
        # 原始快照与预热结果均未被覆盖。
        self.assertEqual(record["warmup"], warmed["warmup"])
        self.assertEqual(record["config"], first["config"])
        self.assertEqual(record["model"], first["model"])
        self.assertEqual(record["sample"], first["sample"])

    def test_running_state_blocks_until_forced(self):
        created, _ = self.prepare()
        calibration_id = created["calibration_id"]
        CalibrationStore(self.settings).update(calibration_id, status="running")
        self.install_runner(LevelRunner(delay=0))

        blocked = self.post_concurrent(calibration_id)
        self.assertEqual(blocked.status_code, 409, blocked.text)

        forced = self.post_concurrent(calibration_id, force=True)
        self.assertEqual(forced.status_code, 200, forced.text)
        self.assertEqual(forced.json()["concurrent_calibration"]["status"], "succeeded")

    def test_failed_run_can_be_retried(self):
        created, _ = self.prepare()
        calibration_id = created["calibration_id"]
        target = created["sample"]["user_ids"][2]
        self.install_runner(LevelRunner(delay=0, failures={target}))
        self.assertEqual(self.post_concurrent(calibration_id).status_code, 200)
        self.assertEqual(self.stored(calibration_id)["status"], "failed")

        self.install_runner(LevelRunner(delay=0))
        retry = self.post_concurrent(calibration_id)
        self.assertEqual(retry.status_code, 200, retry.text)
        concurrent = retry.json()["concurrent_calibration"]
        self.assertEqual(concurrent["status"], "succeeded")
        self.assertEqual(concurrent["attempt"], 2)
        self.assertEqual(len(retry.json()["concurrent_calibration_history"]), 1)

    def test_same_calibration_cannot_run_twice(self):
        created, _ = self.prepare()
        calibration_id = created["calibration_id"]
        started = threading.Event()
        release = threading.Event()

        def blocking_runner(spec):
            started.set()
            release.wait(timeout=5)
            return worker_result(spec["user_id"])

        self.install_runner(blocking_runner)
        service = self.app.state.calibration_concurrent_service
        errors = []

        def run():
            try:
                service.run(calibration_id, agent_count=1, levels=[1])
            except Exception as error:  # 记录，供断言
                errors.append(error)

        thread = threading.Thread(target=run)
        thread.start()
        self.assertTrue(started.wait(timeout=5))
        try:
            blocked = self.post_concurrent(calibration_id)
            self.assertEqual(blocked.status_code, 409, blocked.text)
        finally:
            release.set()
            thread.join(timeout=10)
        self.assertEqual(errors, [])
        self.assertEqual(self.stored(calibration_id)["status"], "succeeded")

    def test_persistence_and_no_api_key(self):
        created, _ = self.prepare()
        calibration_id = created["calibration_id"]
        specs = []

        def runner(spec):
            specs.append(spec)
            output = Path(spec["output"])
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(
                json.dumps(worker_result(spec["user_id"])), encoding="utf-8"
            )
            return worker_result(spec["user_id"])

        self.install_runner(runner)
        response = self.post_concurrent(calibration_id)
        self.assertEqual(response.status_code, 200, response.text)

        stored = self.stored(calibration_id)
        self.assertEqual(stored["status"], "succeeded")
        self.assertEqual(stored["concurrent_calibration"]["status"], "succeeded")
        self.assertEqual(len(stored["concurrent_calibration"]["concurrency_levels"]), 2)
        self.assertEqual(
            stored["concurrent_calibration"]["execution_profile"]["force_activate"], True
        )
        self.assertNotIn(API_KEY, json.dumps(stored, ensure_ascii=False))
        for spec in specs:
            self.assertIn("concurrency_level", spec)
            self.assertTrue(Path(spec["output"]).is_file())
            self.assertTrue(
                Path(spec["output"]).resolve().is_relative_to(
                    self.settings.runs_dir.resolve() / "_benchmark"
                )
            )


if __name__ == "__main__":
    unittest.main()

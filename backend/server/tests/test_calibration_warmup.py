"""Serial calibration warmup: preflight guards, serial execution, persistence."""
import hashlib
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from benchmark.calibration_store import CalibrationStore
from server.app.main import create_app
from server.process_manager import ProcessManager
from server.registry import RunRegistry
from server.tests.test_api_compat import create_fixture_settings

API_KEY = "top-secret-key"

POPULATION = (
    [("技术面", "普通股民")] * 10
    + [("技术面", "小博主")] * 6
    + [("基本面", "大V")] * 4
    + [("基本面", "普通股民")] * 20
)


def install_population(database, population):
    """40 个 Agent，账户快照落在校准日前一天（2023-06-14）。"""
    with sqlite3.connect(database) as connection:
        connection.execute("DELETE FROM Profiles")
        connection.execute("DELETE FROM Strategy")
        for index, (strategy, user_type) in enumerate(population, start=1):
            user_id = f"u{index:02d}"
            connection.execute(
                """INSERT INTO Profiles (
                    user_id, user_type, gender, location, current_cash,
                    total_value, return_rate, cur_positions, created_at
                ) VALUES(?,?,?,?,?,?,?,?,?)""",
                (
                    user_id,
                    user_type,
                    "F",
                    "Shanghai",
                    100.0,
                    110.0,
                    0.1,
                    "{}",
                    "2023-06-14 00:00:00",
                ),
            )
            connection.execute("INSERT INTO Strategy VALUES(?, ?)", (user_id, strategy))


def worker_result(user_id, **overrides):
    """Shape of ``benchmark.calibration_worker.run`` output."""
    result = {
        "user_id": user_id,
        "status": "succeeded",
        "started_at": "2023-06-15T09:00:00.000",
        "ended_at": "2023-06-15T09:00:01.000",
        "duration_ms": 1000.0,
        "agent_duration_ms": 900.0,
        "llm_calls": 3,
        "llm_failed_calls": 0,
        "llm_errors": [],
        "prompt_tokens": 1200,
        "completion_tokens": 300,
        "total_tokens": 1500,
        "tokens_complete": True,
        "decision": {"stock_decisions": 2},
        "timing": {"preparation_ms": 10.0, "agent_init_ms": 40.0, "decision_ms": 850.0},
        "isolation": {"seed_db_unchanged": True},
        "error": None,
    }
    result.update(overrides)
    return result


class RecordingRunner:
    """Fake worker: records call order and proves calls never overlap."""

    def __init__(self, failures=(), delay=0.005, tokens=True):
        self.calls = []
        self.failures = set(failures)
        self.delay = delay
        self.tokens = tokens
        self.active = 0
        self.max_active = 0

    def __call__(self, spec):
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        self.calls.append(spec["user_id"])
        try:
            time.sleep(self.delay)
            if spec["user_id"] in self.failures:
                raise RuntimeError(f"模型连接失败：{API_KEY} invalid")
            if not self.tokens:
                return worker_result(
                    spec["user_id"],
                    prompt_tokens=None,
                    completion_tokens=None,
                    total_tokens=None,
                    tokens_complete=False,
                )
            return worker_result(spec["user_id"])
        finally:
            self.active -= 1


class CalibrationWarmupTests(unittest.TestCase):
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
        return response.json()

    def create_calibration(self, **payload):
        body = {
            "formal_user_count": 40,
            "sample_count": 4,
            "sampling_rule": "user_id_prefix",
            "calibration_date": "2023-06-15",
        }
        body.update(payload)
        response = self.client.post("/api/benchmark/calibrations", json=body)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def install_runner(self, runner):
        self.app.state.calibration_warmup_service.runner = runner

    def post_warmup(self, calibration_id, **payload):
        body = payload or None
        return self.client.post(
            f"/api/benchmark/calibrations/{calibration_id}/warmup", json=body
        )

    def stored(self, calibration_id):
        path = self.folder / f"calibration_{calibration_id}.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def write_stored(self, calibration_id, mutate):
        record = self.stored(calibration_id)
        mutate(record)
        path = self.folder / f"calibration_{calibration_id}.json"
        path.write_text(
            json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def digest(self, path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    # -- preflight ---------------------------------------------------------

    def test_missing_calibration_is_not_found(self):
        response = self.post_warmup("does-not-exist", agent_limit=1)
        self.assertEqual(response.status_code, 404)
        payload = response.json()
        message = payload.get("error") or payload.get("detail") or ""
        self.assertIn("找不到校准任务", message)

    def test_model_drift_is_rejected(self):
        created = self.create_calibration()
        self.save_model(model_name="qwen-max")
        before = self.stored(created["calibration_id"])

        response = self.post_warmup(created["calibration_id"])
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("不一致", response.json()["error"])
        self.assertIn("重新创建校准任务", response.json()["error"])

        after = self.stored(created["calibration_id"])
        self.assertEqual(after["status"], "configured")
        self.assertIsNone(after.get("warmup"))
        self.assertEqual(after["model"], before["model"])
        self.assertEqual(after["sample"], before["sample"])

    def test_unconfigured_model_is_rejected(self):
        created = self.create_calibration()
        (self.root / "config" / "api.yaml").write_text("{}\n", encoding="utf-8")
        response = self.post_warmup(created["calibration_id"])
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("模型", response.json()["error"])

    def test_broken_sample_list_is_rejected(self):
        created = self.create_calibration()
        calibration_id = created["calibration_id"]

        cases = [
            lambda record: record["sample"].__setitem__("user_ids", None),
            lambda record: record["sample"].__setitem__("user_ids", ["u01", "u01"]),
            lambda record: record["sample"].__setitem__("selected_count", 99),
        ]
        original = self.stored(calibration_id)
        for mutate in cases:
            with self.subTest(mutate=mutate):
                path = self.folder / f"calibration_{calibration_id}.json"
                path.write_text(
                    json.dumps(original, ensure_ascii=False), encoding="utf-8"
                )
                self.write_stored(calibration_id, mutate)
                response = self.post_warmup(calibration_id, agent_limit=1)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(self.stored(calibration_id)["status"], "configured")

    def test_missing_seed_database_is_rejected(self):
        created = self.create_calibration()
        self.database.unlink()
        response = self.post_warmup(created["calibration_id"])
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("种子数据库", response.json()["error"])

    def test_calibration_date_data_must_be_readable(self):
        created = self.create_calibration()
        with sqlite3.connect(self.database) as connection:
            connection.execute("DELETE FROM StockData")
        response = self.post_warmup(created["calibration_id"])
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("行情数据", response.json()["error"])

    def test_agent_without_previous_day_profile_is_rejected(self):
        created = self.create_calibration(calibration_date="2023-06-20")
        response = self.post_warmup(created["calibration_id"])
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("账户快照", response.json()["error"])

    def test_agent_limit_above_first_version_budget_is_rejected(self):
        created = self.create_calibration()
        response = self.post_warmup(created["calibration_id"], agent_limit=5)
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("最多", response.json()["error"])

    # -- execution ---------------------------------------------------------

    def test_serial_success_records_each_agent(self):
        created = self.create_calibration()
        calibration_id = created["calibration_id"]
        runner = RecordingRunner()
        self.install_runner(runner)
        database_before = self.digest(self.database)
        record_before = self.stored(calibration_id)

        response = self.post_warmup(calibration_id)
        self.assertEqual(response.status_code, 200, response.text)
        record = response.json()
        warmup = record["warmup"]

        self.assertEqual(warmup["status"], "succeeded")
        self.assertEqual(record["status"], "succeeded")
        self.assertEqual(warmup["planned_count"], 2)
        self.assertEqual(warmup["executed_count"], 2)
        self.assertEqual(warmup["success_count"], 2)
        self.assertEqual(warmup["failure_count"], 0)
        self.assertIsInstance(warmup["total_wall_time_ms"], (int, float))
        self.assertGreaterEqual(warmup["total_wall_time_ms"], 0)
        self.assertEqual(warmup["execution"]["mode"], "serial")
        self.assertEqual(warmup["execution"]["concurrency"], 1)

        # 串行：不存在并发执行，顺序与样本名单一致。
        self.assertEqual(runner.max_active, 1)
        self.assertEqual(runner.calls, created["sample"]["user_ids"][:2])
        self.assertEqual(
            [agent["user_id"] for agent in warmup["agents"]],
            created["sample"]["user_ids"][:2],
        )

        for agent in warmup["agents"]:
            self.assertEqual(agent["status"], "succeeded")
            self.assertIsNotNone(agent["duration_ms"])
            self.assertIsNotNone(agent["started_at"])
            self.assertIsNotNone(agent["ended_at"])
            self.assertEqual(agent["llm_calls"], 3)
            self.assertEqual(agent["prompt_tokens"], 1200)
            self.assertEqual(agent["completion_tokens"], 300)
            self.assertIsNone(agent["error"])

        self.assertEqual(warmup["duration_summary"]["count"], 2)
        self.assertIsNotNone(warmup["duration_summary"]["median_ms"])

        profile = warmup["execution_profile"]
        self.assertEqual(profile["calibration_date"], "2023-06-15")
        self.assertTrue(profile["is_first_day"])
        self.assertTrue(profile["force_activate"])
        self.assertFalse(profile["is_top_user"])
        self.assertFalse(profile["is_random_trader"])
        self.assertFalse(profile["news_enabled"])
        self.assertFalse(profile["forum_enabled"])
        self.assertTrue(profile["note"])

        # 模型指纹与快照一致，且不含凭证。
        self.assertEqual(warmup["model"]["fingerprint"], record["model"]["fingerprint"])
        self.assertEqual(warmup["model"]["model_name"], "qwen-plus")

        # 源库未被修改；config/model/sample 快照保持原样。
        self.assertEqual(self.digest(self.database), database_before)
        self.assertTrue(warmup["source_database"]["unchanged"])
        self.assertEqual(
            warmup["source_database"]["sha256_before"],
            warmup["source_database"]["sha256_after"],
        )
        after = self.stored(calibration_id)
        self.assertEqual(after["config"], record_before["config"])
        self.assertEqual(after["model"], record_before["model"])
        self.assertEqual(after["sample"], record_before["sample"])
        self.assertEqual(after["population"], record_before["population"])
        self.assertNotIn(API_KEY, json.dumps(after, ensure_ascii=False))

    def test_tokens_stay_null_when_the_model_reports_none(self):
        created = self.create_calibration()
        self.install_runner(RecordingRunner(tokens=False))
        response = self.post_warmup(created["calibration_id"], agent_limit=1)
        self.assertEqual(response.status_code, 200, response.text)
        agent = response.json()["warmup"]["agents"][0]
        self.assertIsNone(agent["prompt_tokens"])
        self.assertIsNone(agent["completion_tokens"])
        self.assertFalse(agent["tokens_complete"])
        self.assertNotEqual(agent["prompt_tokens"], 0)

    def test_agent_failure_is_recorded_without_losing_earlier_results(self):
        created = self.create_calibration()
        calibration_id = created["calibration_id"]
        second = created["sample"]["user_ids"][1]
        self.install_runner(RecordingRunner(failures={second}))

        response = self.post_warmup(calibration_id)
        self.assertEqual(response.status_code, 200, response.text)
        record = response.json()
        warmup = record["warmup"]

        self.assertEqual(record["status"], "failed")
        self.assertEqual(warmup["status"], "failed")
        self.assertEqual(warmup["executed_count"], 2)
        self.assertEqual(warmup["success_count"], 1)
        self.assertEqual(warmup["failure_count"], 1)
        self.assertEqual(warmup["agents"][0]["status"], "succeeded")
        failed = warmup["agents"][1]
        self.assertEqual(failed["status"], "failed")
        self.assertIsNone(failed["prompt_tokens"])
        self.assertIn("模型连接失败", failed["error"]["message"])
        # 失败 Agent 的耗时不计入成功分布。
        self.assertEqual(warmup["duration_summary"]["count"], 1)

        stored = self.stored(calibration_id)
        self.assertEqual(stored["status"], "failed")
        self.assertEqual(len(stored["warmup"]["agents"]), 2)
        # 密钥不会进入结果文件。
        self.assertNotIn(API_KEY, json.dumps(stored, ensure_ascii=False))
        self.assertIn("***", failed["error"]["message"])

    def test_successful_warmup_is_not_silently_rerun(self):
        created = self.create_calibration()
        calibration_id = created["calibration_id"]
        runner = RecordingRunner()
        self.install_runner(runner)
        self.assertEqual(self.post_warmup(calibration_id).status_code, 200)

        response = self.post_warmup(calibration_id)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.stored(calibration_id)["warmup"]["attempt"], 1)

        forced = self.post_warmup(calibration_id, force=True)
        self.assertEqual(forced.status_code, 200, forced.text)
        warmup = forced.json()["warmup"]
        self.assertEqual(warmup["attempt"], 2)
        self.assertEqual(len(forced.json()["warmup_history"]), 1)
        self.assertEqual(len(runner.calls), 4)

    def test_running_state_blocks_until_forced(self):
        created = self.create_calibration()
        calibration_id = created["calibration_id"]
        CalibrationStore(self.settings).update(calibration_id, status="running")
        self.install_runner(RecordingRunner(delay=0))

        blocked = self.post_warmup(calibration_id)
        self.assertEqual(blocked.status_code, 409, blocked.text)

        forced = self.post_warmup(calibration_id, force=True)
        self.assertEqual(forced.status_code, 200, forced.text)
        self.assertEqual(forced.json()["status"], "succeeded")

    def test_failed_warmup_can_be_retried(self):
        created = self.create_calibration()
        calibration_id = created["calibration_id"]
        second = created["sample"]["user_ids"][1]
        self.install_runner(RecordingRunner(failures={second}))
        self.assertEqual(self.post_warmup(calibration_id).status_code, 200)
        self.assertEqual(self.stored(calibration_id)["status"], "failed")

        self.install_runner(RecordingRunner())
        retry = self.post_warmup(calibration_id)
        self.assertEqual(retry.status_code, 200, retry.text)
        warmup = retry.json()["warmup"]
        self.assertEqual(warmup["status"], "succeeded")
        self.assertEqual(warmup["attempt"], 2)
        history = retry.json()["warmup_history"]
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["status"], "failed")

    def test_results_are_persisted_on_disk(self):
        created = self.create_calibration()
        calibration_id = created["calibration_id"]
        specs = []

        def runner(spec):
            specs.append(spec)
            output = Path(spec["output"])
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(
                json.dumps(worker_result(spec["user_id"]), ensure_ascii=False),
                encoding="utf-8",
            )
            return worker_result(spec["user_id"])

        self.install_runner(runner)
        self.post_warmup(calibration_id)

        path = self.folder / f"calibration_{calibration_id}.json"
        self.assertTrue(path.is_file())
        stored = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(stored["warmup"]["success_count"], 2)
        self.assertEqual(stored["status"], "succeeded")
        self.assertIsNone(stored["result"])

        # 每个 Agent 的隔离结果文件落在 runs/_benchmark 下，不是 runs/<run_id>。
        runs_root = self.settings.runs_dir.resolve()
        for spec in specs:
            output = Path(spec["output"]).resolve()
            self.assertTrue(output.is_file())
            self.assertTrue(output.is_relative_to(runs_root / "_benchmark"))
        artifacts = (
            runs_root
            / "_benchmark"
            / "calibrations"
            / "warmup"
            / calibration_id
        )
        self.assertEqual(
            sorted(item.name for item in artifacts.glob("*.json")),
            sorted(f"{user_id}.json" for user_id in created["sample"]["user_ids"][:2]),
        )

    def test_source_database_change_is_reported(self):
        created = self.create_calibration()
        calibration_id = created["calibration_id"]

        def tamper(spec):
            with sqlite3.connect(self.database) as connection:
                connection.execute(
                    "INSERT INTO Strategy VALUES(?, ?)", ("u01", "技术面")
                )
            return worker_result(spec["user_id"])

        self.install_runner(tamper)
        response = self.post_warmup(calibration_id, agent_limit=1)
        self.assertEqual(response.status_code, 200, response.text)
        warmup = response.json()["warmup"]
        self.assertFalse(warmup["source_database"]["unchanged"])
        self.assertEqual(warmup["status"], "failed")
        self.assertIn("源数据库", warmup["error"]["message"])


if __name__ == "__main__":
    unittest.main()

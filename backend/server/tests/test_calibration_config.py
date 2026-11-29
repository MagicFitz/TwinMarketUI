"""Calibration configuration snapshot: validation, model reuse and drift."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from server.app.main import create_app
from server.process_manager import ProcessManager
from server.registry import RunRegistry
from server.run_service import DEFAULTS as FORMAL_DEFAULTS
from server.tests.test_api_compat import create_fixture_settings


class CalibrationConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.settings = create_fixture_settings(self.root)
        self._add_agents(40)
        self.registry = RunRegistry(self.settings.registry_path)
        self.client = TestClient(
            create_app(
                self.settings,
                registry=self.registry,
                manager=ProcessManager(self.registry, self.settings),
            )
        )
        self.folder = self.settings.runs_dir / "_benchmark" / "calibrations"

    def tearDown(self):
        self.temp.cleanup()

    def _add_agents(self, count):
        """The shared fixture ships one user; calibration needs a larger pool."""
        database = self.root / "data" / "sys_1000.db"
        with sqlite3.connect(database) as connection:
            for index in range(2, count + 1):
                connection.execute(
                    """INSERT INTO Profiles (
                        user_id, user_type, location, gender, current_cash,
                        total_value, return_rate, cur_positions, created_at
                    ) VALUES(?,?,?,?,?,?,?,?,?)""",
                    (str(index), "retail", "Shanghai", "F", 100.0, 110.0, 0.1, "{}", "2023-06-15"),
                )
                connection.execute("INSERT INTO Strategy VALUES(?, ?)", (str(index), "hold"))

    def save_model(self, **fields):
        response = self.client.put("/api/settings/models/language", json=fields)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def stored_records(self):
        return sorted(self.folder.glob("calibration_*.json")) if self.folder.is_dir() else []

    def test_model_configuration_is_required(self):
        # 设置页尚未保存 Base URL：不得创建看似有效的校准任务。
        response = self.client.post(
            "/api/benchmark/calibrations", json={"formal_user_count": 40}
        )
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("Base URL", response.json()["error"])

        (self.root / "config" / "api.yaml").write_text("{}\n", encoding="utf-8")
        response = self.client.post(
            "/api/benchmark/calibrations", json={"formal_user_count": 40}
        )
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("模型", response.json()["error"])

        self.assertEqual(self.client.get("/api/benchmark/calibrations").json()["total"], 0)
        self.assertEqual(self.stored_records(), [])

    def test_target_experiment_is_required(self):
        self.save_model(model_name="qwen-plus", base_url="http://127.0.0.1:9/v1", api_key="k")
        response = self.client.post("/api/benchmark/calibrations", json={})
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("目标正式实验", response.json()["error"])
        self.assertEqual(self.stored_records(), [])

        response = self.client.post(
            "/api/benchmark/calibrations",
            json={"run_id": "run-1", "formal_user_count": 40},
        )
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("run_id", response.json()["error"])

    def test_create_records_defaults_and_hides_the_key(self):
        self.save_model(
            model_name="qwen-plus",
            base_url="http://127.0.0.1:9/v1",
            timeout=90,
            api_key="top-secret-key",
        )
        response = self.client.post(
            "/api/benchmark/calibrations", json={"formal_user_count": 40}
        )
        self.assertEqual(response.status_code, 201, response.text)
        record = response.json()

        self.assertEqual(record["status"], "configured")
        self.assertEqual(record["config_version"], "calibration-config-v1")
        self.assertEqual(record["config"]["sample_count"], 30)
        # 并发默认沿用正式实验配置的 max_workers。
        self.assertEqual(record["config"]["concurrency"], FORMAL_DEFAULTS["max_workers"])
        self.assertEqual(record["config"]["sampling_rule"], "stratified")
        self.assertEqual(record["config"]["calibration_date"], "2023-06-15")
        self.assertIsInstance(record["config"]["random_seed"], int)
        self.assertEqual(record["population"]["requested_user_count"], 40)
        self.assertEqual(record["population"]["selected_count"], 40)
        self.assertEqual(record["population"]["selection_rule"], "user_id_ascending_prefix")

        self.assertEqual(record["model"]["model_name"], "qwen-plus")
        self.assertEqual(record["model"]["timeout"], 90)
        self.assertTrue(record["model"]["api_key_configured"])
        self.assertTrue(record["model"]["fingerprint"])
        self.assertTrue(record["model_status"]["matches"])

        self.assertNotIn("top-secret-key", json.dumps(record))
        files = self.stored_records()
        self.assertEqual(len(files), 1)
        stored = json.loads(files[0].read_text(encoding="utf-8"))
        self.assertNotIn("top-secret-key", json.dumps(stored))
        self.assertNotIn("api_key", stored["model"])
        self.assertIsNone(stored["result"])
        self.assertEqual(stored["formal_baseline"]["source"], "explicit")
        self.assertEqual(stored["formal_baseline"]["user_count"], 40)
        self.assertEqual(stored["sample"]["selected_count"], 30)

    def test_history_snapshot_ignores_later_model_change(self):
        self.save_model(
            model_name="qwen-plus", base_url="http://127.0.0.1:9/v1", api_key="top-secret-key"
        )
        created = self.client.post(
            "/api/benchmark/calibrations", json={"formal_user_count": 40}
        ).json()
        self.save_model(model_name="qwen-max", base_url="http://127.0.0.1:9/v1")

        detail = self.client.get(
            f"/api/benchmark/calibrations/{created['calibration_id']}"
        ).json()
        self.assertEqual(detail["model"]["model_name"], "qwen-plus")
        self.assertTrue(detail["model"]["api_key_configured"])
        self.assertFalse(detail["model_status"]["matches"])
        self.assertTrue(detail["model_status"]["current_configured"])
        self.assertIn("model_name", detail["model_status"]["changed_fields"])

        listed = self.client.get("/api/benchmark/calibrations").json()["items"][0]
        self.assertEqual(listed["model"]["model_name"], "qwen-plus")
        self.assertFalse(listed["model_status"]["matches"])

        # 清空模型配置后，历史快照仍可读取，并明确标记当前配置不可用。
        (self.root / "config" / "api.yaml").write_text("{}\n", encoding="utf-8")
        detail = self.client.get(
            f"/api/benchmark/calibrations/{created['calibration_id']}"
        ).json()
        self.assertEqual(detail["model"]["model_name"], "qwen-plus")
        self.assertFalse(detail["model_status"]["current_configured"])

    def test_invalid_parameters_are_rejected_without_a_record(self):
        self.save_model(model_name="qwen-plus", base_url="http://127.0.0.1:9/v1", api_key="k")
        cases = [
            {"formal_user_count": 40, "sample_count": 0},
            {"formal_user_count": 40, "sample_count": 41},
            {"formal_user_count": 40, "concurrency": 0},
            {"formal_user_count": 40, "sampling_rule": "magic"},
            {"formal_user_count": 40, "calibration_date": "2023-13-40"},
            # 校准样本不得超过目标实验的 Agent 数，而不是种子库总量。
            {"formal_user_count": 10, "sample_count": 20},
        ]
        for payload in cases:
            with self.subTest(payload=payload):
                response = self.client.post("/api/benchmark/calibrations", json=payload)
                self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.client.get("/api/benchmark/calibrations").json()["total"], 0)
        self.assertEqual(self.stored_records(), [])

    def test_explicit_parameters_are_recorded_verbatim(self):
        self.save_model(model_name="qwen-plus", base_url="http://127.0.0.1:9/v1", api_key="k")
        response = self.client.post(
            "/api/benchmark/calibrations",
            json={
                "formal_user_count": 40,
                "formal_max_workers": 6,
                "sample_count": 12,
                "concurrency": 4,
                "sampling_rule": "user_id_prefix",
                "random_seed": 7,
                "calibration_date": "2023-06-19",
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(
            response.json()["config"],
            {
                "sample_count": 12,
                "concurrency": 4,
                "sampling_rule": "user_id_prefix",
                "random_seed": 7,
                "calibration_date": "2023-06-19",
            },
        )
        self.assertEqual(response.json()["formal_baseline"]["max_workers"], 6)
        self.assertEqual(response.json()["formal_baseline"]["max_workers_source"], "explicit")

    def test_existing_run_supplies_the_formal_parameters(self):
        self.save_model(model_name="qwen-plus", base_url="http://127.0.0.1:9/v1", api_key="k")
        folder = self.settings.runs_dir / "run-fixture"
        folder.mkdir()
        self.registry.create(
            "run-fixture",
            "小规模实验",
            "",
            {
                "user_count": 12,
                "max_workers": 3,
                "activate_prob": 0.2,
                "start_date": "2023-06-15",
            },
            folder,
        )
        response = self.client.post(
            "/api/benchmark/calibrations", json={"run_id": "run-fixture", "sample_count": 5}
        )
        self.assertEqual(response.status_code, 201, response.text)
        record = response.json()
        self.assertEqual(record["formal_baseline"]["source"], "run")
        self.assertEqual(record["formal_baseline"]["run_id"], "run-fixture")
        self.assertEqual(record["formal_baseline"]["user_count"], 12)
        self.assertEqual(record["formal_baseline"]["max_workers_source"], "run")
        # 并发默认继承目标实验的 max_workers，且抽样总体只取前 12 个 Agent。
        self.assertEqual(record["config"]["concurrency"], 3)
        self.assertEqual(record["population"]["selected_count"], 12)
        self.assertEqual(record["sample"]["selected_count"], 5)

    def test_unknown_run_is_not_found(self):
        self.save_model(model_name="qwen-plus", base_url="http://127.0.0.1:9/v1", api_key="k")
        response = self.client.post(
            "/api/benchmark/calibrations", json={"run_id": "missing-run"}
        )
        self.assertEqual(response.status_code, 404)

    def test_unknown_calibration_id_is_not_found(self):
        response = self.client.get("/api/benchmark/calibrations/does-not-exist")
        self.assertEqual(response.status_code, 404)


if __name__ == "__main__":
    unittest.main()

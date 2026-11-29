"""Calibration sampling: population, stratified allocation and reproducibility."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from server.services.agent_samples import AgentSampleService, allocate_strata
from server.services.calibration_tasks import CalibrationTaskService
from server.tests.test_api_compat import create_fixture_settings

# 目标总体：40 个 Agent，覆盖 4 个 strategy × user_type 分层。
POPULATION = (
    [("技术面", "普通股民")] * 10
    + [("技术面", "小博主")] * 6
    + [("基本面", "大V")] * 4
    + [("基本面", "普通股民")] * 20
)


def user_ids(agents):
    return {agent["user_id"] for agent in agents}


def install_population(database, population):
    """Replace seed content with a controlled two-field population."""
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
                (user_id, user_type, "F", "Shanghai", 100.0, 110.0, 0.1, "{}", "2023-06-15"),
            )
            connection.execute("INSERT INTO Strategy VALUES(?, ?)", (user_id, strategy))


class StratifiedSamplingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.settings = create_fixture_settings(self.root)
        self.database = self.root / "data" / "sys_1000.db"
        install_population(self.database, POPULATION)
        self.service = AgentSampleService(self.settings)

    def tearDown(self):
        self.temp.cleanup()

    def _install_population(self, population):
        install_population(self.database, population)

    def strata_counts(self, sample):
        return {item["key"]: item["sample_count"] for item in sample["strata"]}

    def test_population_follows_formal_prefix(self):
        population = self.service.population(12)
        self.assertEqual(population["selection_rule"], "user_id_ascending_prefix")
        self.assertEqual(population["requested_user_count"], 12)
        self.assertEqual(population["available_count"], 40)
        self.assertEqual(
            [agent["user_id"] for agent in population["agents"]],
            [f"u{index:02d}" for index in range(1, 13)],
        )

    def test_stratified_allocation_is_proportional_and_covers_every_stratum(self):
        result = self.service.sample_agents(
            user_count=40, sample_count=10, rule="stratified", random_seed=11
        )
        sample = result["sample"]
        self.assertEqual(sample["selected_count"], 10)
        self.assertEqual(
            self.strata_counts(sample),
            {"技术面 × 普通股民": 2, "技术面 × 小博主": 2, "基本面 × 大V": 2, "基本面 × 普通股民": 4},
        )
        self.assertTrue(all(item["sample_count"] >= 1 for item in sample["strata"]))
        self.assertEqual(
            sum(item["sample_count"] for item in sample["strata"]), sample["selected_count"]
        )
        self.assertEqual(sum(item["population_count"] for item in sample["strata"]), 40)

    def test_capacity_limited_stratum_redistributes_seats(self):
        self.assertEqual(allocate_strata({"a": 1, "b": 9}, 5), {"a": 1, "b": 4})
        allocation = allocate_strata({"a": 1, "b": 1, "c": 8}, 10)
        self.assertEqual(allocation, {"a": 1, "b": 1, "c": 8})
        self.assertEqual(sum(allocation.values()), 10)

    def test_sample_smaller_than_stratum_count(self):
        result = self.service.sample_agents(
            user_count=40, sample_count=2, rule="stratified", random_seed=3
        )
        sample = result["sample"]
        self.assertEqual(sample["selected_count"], 2)
        self.assertEqual(sum(item["sample_count"] for item in sample["strata"]), 2)
        self.assertTrue(all(item["sample_count"] <= 1 for item in sample["strata"]))

    def test_same_seed_reproduces_the_same_sample(self):
        first = self.service.sample_agents(
            user_count=40, sample_count=10, rule="stratified", random_seed=20260916
        )
        second = self.service.sample_agents(
            user_count=40, sample_count=10, rule="stratified", random_seed=20260916
        )
        self.assertEqual(first["sample"]["user_ids"], second["sample"]["user_ids"])

    def test_different_seed_can_change_the_sample(self):
        samples = {
            tuple(
                self.service.sample_agents(
                    user_count=40, sample_count=10, rule="stratified", random_seed=seed
                )["sample"]["user_ids"]
            )
            for seed in (1, 2, 3)
        }
        self.assertGreater(len(samples), 1)

    def test_sample_has_no_duplicates_and_stays_inside_the_population(self):
        result = self.service.sample_agents(
            user_count=25, sample_count=12, rule="stratified", random_seed=5
        )
        sample = result["sample"]
        selected = sample["user_ids"]
        self.assertEqual(len(selected), len(set(selected)))
        population_ids = {
            agent["user_id"] for agent in self.service.population(25)["agents"]
        }
        self.assertTrue(set(selected).issubset(population_ids))

    def test_sample_count_above_target_experiment_is_rejected(self):
        with self.assertRaises(ValueError) as raised:
            self.service.sample_agents(
                user_count=12, sample_count=13, rule="stratified", random_seed=5
            )
        self.assertIn("12", str(raised.exception))

    def test_prefix_rule_keeps_the_formal_prefix(self):
        result = self.service.sample_agents(
            user_count=40, sample_count=5, rule="user_id_prefix", random_seed=99
        )
        self.assertEqual(
            result["sample"]["user_ids"], [f"u{index:02d}" for index in range(1, 6)]
        )
        # 前缀抽样不受随机种子影响。
        other = self.service.sample_agents(
            user_count=40, sample_count=5, rule="user_id_prefix", random_seed=1
        )
        self.assertEqual(result["sample"]["user_ids"], other["sample"]["user_ids"])

    def test_blank_and_unknown_categories_are_recorded_not_dropped(self):
        self._install_population(
            POPULATION
            + [(None, "普通股民"), ("", ""), ("未知策略", "普通股民")]
        )
        result = self.service.sample_agents(
            user_count=43, sample_count=13, rule="stratified", random_seed=8
        )
        sample = result["sample"]
        keys = {item["key"] for item in sample["strata"]}
        self.assertIn("未识别 × 普通股民", keys)
        self.assertIn("未识别 × 未识别", keys)
        self.assertIn("未知策略 × 普通股民", keys)
        self.assertEqual(sum(item["population_count"] for item in sample["strata"]), 43)
        unrecognized = sample["unrecognized"]
        self.assertEqual(unrecognized["blank_fields"], {"strategy": 2, "user_type": 1})
        self.assertGreaterEqual(unrecognized["agent_count"], 3)
        self.assertTrue(set(unrecognized["strata"]).issubset(keys))
        self.assertEqual(sample["selected_count"], 13)

    def test_unexpected_schema_is_reported(self):
        with sqlite3.connect(self.database) as connection:
            connection.execute("DROP TABLE Strategy")
        with self.assertRaises(ValueError) as raised:
            self.service.population(10)
        self.assertIn("Strategy", str(raised.exception))

        with sqlite3.connect(self.database) as connection:
            connection.execute("CREATE TABLE Strategy (user_id TEXT)")
        with self.assertRaises(ValueError) as raised:
            self.service.population(10)
        self.assertIn("strategy", str(raised.exception))


class CalibrationSamplePersistenceTests(unittest.TestCase):
    """The stored sample list must survive later database changes."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.settings = create_fixture_settings(self.root)
        self.database = self.root / "data" / "sys_1000.db"
        install_population(self.database, POPULATION)
        (self.root / "config" / "api.yaml").write_text(
            "model_name: fixture-model\nbase_url: http://127.0.0.1:9/v1\ntimeout: 30\n",
            encoding="utf-8",
        )
        self.service = CalibrationTaskService(self.settings)

    def tearDown(self):
        self.temp.cleanup()

    def test_stored_sample_is_not_resampled_on_read(self):
        record = self.service.create(
            formal_user_count=40, sample_count=10, random_seed=4
        )
        stored_ids = record["sample"]["user_ids"]
        self.assertEqual(len(stored_ids), 10)

        # 修改种子库：删除部分被抽样用户并改写策略，模拟数据变化。
        with sqlite3.connect(self.database) as connection:
            for user_id in stored_ids[:3]:
                connection.execute("DELETE FROM Profiles WHERE user_id = ?", (user_id,))
                connection.execute("DELETE FROM Strategy WHERE user_id = ?", (user_id,))
            connection.execute("UPDATE Strategy SET strategy = '基本面' WHERE strategy = '技术面'")

        detail = self.service.get(record["calibration_id"])
        self.assertEqual(detail["sample"]["user_ids"], stored_ids)
        self.assertEqual(detail["sample"]["selected_count"], 10)
        self.assertEqual(detail["population"]["selected_count"], 40)

        # 落盘文件与读取结果一致，且不含密钥。
        files = list((self.settings.runs_dir / "_benchmark" / "calibrations").glob("*.json"))
        self.assertEqual(len(files), 1)
        stored = json.loads(files[0].read_text(encoding="utf-8"))
        self.assertEqual(stored["sample"]["user_ids"], stored_ids)
        self.assertNotIn("api_key", stored["model"])


if __name__ == "__main__":
    unittest.main()

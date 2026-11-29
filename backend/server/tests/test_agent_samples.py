import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from server.app.main import create_app
from server.process_manager import ProcessManager
from server.registry import RunRegistry
from server.settings import Settings


def create_settings(root: Path) -> Settings:
    data_dir = root / "data"
    runs_dir = root / "runs"
    data_dir.mkdir(parents=True)
    runs_dir.mkdir()
    (root / "config").mkdir(parents=True)
    (root / "docs").mkdir(parents=True)

    db = data_dir / "sys_1000.db"
    with sqlite3.connect(db) as connection:
        connection.executescript(
            """
            CREATE TABLE Profiles (
                user_id TEXT, gender TEXT, location TEXT, user_type TEXT,
                bh_disposition_effect_category TEXT, bh_lottery_preference_category TEXT,
                bh_annual_turnover_category TEXT, bh_underdiversification_category TEXT,
                trade_count_category TEXT, ini_cash REAL, total_value REAL,
                return_rate REAL, cur_positions TEXT, fol_ind TEXT, created_at TEXT
            );
            CREATE TABLE Strategy (user_id TEXT, strategy TEXT);
            """
        )
        rows = [
            ("10000000001", "基本面", "男", "上海", '{"MEI": {"shares": 100}}', '["制造业"]'),
            ("10000000002", "技术面", "女", "北京", "{}", "[]"),
            ("10000000003", "技术面", "男", "深圳", '{"TLEI": {"shares": 50}, "MEI": {"shares": 20}}', '["能源"]'),
        ]
        for user_id, strategy, gender, location, positions, industries in rows:
            connection.execute(
                """INSERT INTO Profiles VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (user_id, gender, location, "普通股民", "高", "低", "中", "低", "中",
                 10_000_000.0, 10_456_564.0, 4.6, positions, industries, "2023-06-14 00:00:00"),
            )
            connection.execute("INSERT INTO Strategy VALUES(?,?)", (user_id, strategy))

    return Settings(
        project_root=root.resolve(),
        data_dir=data_dir.resolve(),
        runs_dir=runs_dir.resolve(),
        registry_path=(root / "server" / "data" / "runs.sqlite3").resolve(),
    )


class AgentSamplePreviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.settings = create_settings(Path(self.temp.name))
        registry = RunRegistry(self.settings.registry_path)
        manager = ProcessManager(registry, self.settings)
        self.client = TestClient(create_app(self.settings, registry=registry, manager=manager))
        self.database = self.settings.data_dir / "sys_1000.db"

    def tearDown(self):
        self.temp.cleanup()

    def test_prefix_sample_follows_formal_selection_rule(self):
        response = self.client.get("/api/experiments/agent-samples", params={"user_count": 2})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["selection_rule"], "user_id_ascending_prefix")
        self.assertEqual(body["available_count"], 3)
        self.assertEqual(body["selected_count"], 2)
        self.assertEqual([agent["user_id"] for agent in body["agents"]], ["10000000001", "10000000002"])
        self.assertEqual(body["agents"][0]["strategy"], "基本面")
        self.assertEqual(body["strategy_summary"], {"基本面": 1, "技术面": 1})
        self.assertEqual(
            set(body["agents"][0]),
            {"user_id", "strategy", "gender", "location", "user_type", "total_value", "return_rate"},
        )

    def test_rejects_out_of_range_count(self):
        too_many = self.client.get("/api/experiments/agent-samples", params={"user_count": 4})
        self.assertEqual(too_many.status_code, 422)
        self.assertIn("1 到 3", too_many.json()["error"])

        zero = self.client.get("/api/experiments/agent-samples", params={"user_count": 0})
        self.assertEqual(zero.status_code, 422)

    def test_preview_does_not_write_seed_database(self):
        before = self.database.read_bytes()
        response = self.client.get("/api/experiments/agent-samples", params={"user_count": 3})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.database.read_bytes(), before)

    def test_payload_is_json_serializable(self):
        body = self.client.get("/api/experiments/agent-samples", params={"user_count": 1}).json()
        json.dumps(body, ensure_ascii=False)
        self.assertEqual(body["agents"][0]["gender"], "男")

    def test_duplicate_profile_and_strategy_rows_never_exceed_requested_count(self):
        with sqlite3.connect(self.database) as connection:
            connection.execute(
                """INSERT INTO Profiles VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                ("10000000002", "女", "杭州", "小博主", "低", "高", "中", "低", "中",
                 10_000_000.0, 9_000_000.0, -10.0, "{}", "[]", "2023-06-15 00:00:00"),
            )
            connection.execute("INSERT INTO Strategy VALUES(?,?)", ("10000000002", "基本面"))

        body = self.client.get("/api/experiments/agent-samples", params={"user_count": 2}).json()

        self.assertEqual(body["selected_count"], 2)
        self.assertEqual([agent["user_id"] for agent in body["agents"]], ["10000000001", "10000000002"])
        # 每个用户最多一行：画像取最新快照，策略取首行（与 engine 的 iloc[0] 一致）。
        self.assertEqual(body["agents"][1]["location"], "杭州")
        self.assertEqual(body["agents"][1]["strategy"], "技术面")
        self.assertEqual(body["strategy_summary"], {"基本面": 1, "技术面": 1})


if __name__ == "__main__":
    unittest.main()

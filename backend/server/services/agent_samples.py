"""Read-only preview of the Agent sample a new experiment would use, plus the
calibration sampler built on the same formal-selection rule.

Formal runs shrink ``data/sys_1000.db`` to the first N users ordered by
``user_id`` (see ``simulation/prepare_run.py``).  The Studio should be able to
show that exact sample before a run starts, so this service repeats the same
query instead of inventing a sampling rule of its own.

``population`` and ``sample_agents`` reuse that rule to build the calibration
population and draw a stratified sample from it.  Nothing here writes to the
seed database, instantiates an Agent, or calls a model.

The module deliberately depends only on ``Settings`` and ``ReadOnlyStore``:
it does not import the simulation package, instantiate an Agent, or call a
model.  Every query runs through a ``mode=ro`` connection with
``PRAGMA query_only``, so previewing a sample cannot modify the seed database
or an existing experiment.

``SAMPLE_SQL`` keeps at most one row per sampled user.  The prefix CTE fixes
*which* users are selected; the ranked subqueries then collapse profile
snapshots and strategy rows so a duplicated row can never make the preview
return more Agents than requested.
"""
from __future__ import annotations

import hashlib
import math
import random
import sqlite3
from pathlib import Path
from typing import Any

from server.settings import Settings

from .read_only import ReadOnlyStore

SELECTION_RULE = "user_id_ascending_prefix"

SELECTION_NOTE = (
    "与正式实验一致：按 Profiles.user_id 字符串升序取前 N 个用户，"
    "不做随机抽样，也不按策略或人口统计特征过滤。"
)

# 校准抽样的分层字段与项目实际类别（数据来源：Profiles.user_type、Strategy.strategy）。
STRATIFICATION_FIELDS = ("strategy", "user_type")
UNKNOWN_LABEL = "未识别"
KNOWN_STRATEGIES = ("技术面", "基本面")
KNOWN_USER_TYPES = ("大V", "小博主", "普通股民")

POPULATION_SQL = """
WITH selected AS (
    SELECT DISTINCT user_id
    FROM Profiles
    ORDER BY user_id
    LIMIT ?
),
profile_rows AS (
    SELECT user_id, user_type,
           ROW_NUMBER() OVER (PARTITION BY user_id ORDER BY created_at DESC) AS rn
    FROM Profiles
),
strategy_rows AS (
    SELECT CAST(user_id AS TEXT) AS user_id, strategy,
           ROW_NUMBER() OVER (PARTITION BY CAST(user_id AS TEXT) ORDER BY rowid ASC) AS rn
    FROM Strategy
)
SELECT
    CAST(p.user_id AS TEXT) AS user_id,
    p.user_type             AS user_type,
    s.strategy              AS strategy
FROM selected x
JOIN profile_rows p ON p.user_id = x.user_id AND p.rn = 1
LEFT JOIN strategy_rows s ON s.user_id = CAST(p.user_id AS TEXT) AND s.rn = 1
ORDER BY x.user_id
"""


def _category(value: Any, known: tuple[str, ...]) -> tuple[str, bool]:
    """Normalise a stratification value; blanks become an explicit unknown label."""
    text = str(value).strip() if value is not None else ""
    if not text:
        return UNKNOWN_LABEL, False
    return text, text in known


def allocate_strata(sizes: dict[str, int], sample_count: int) -> dict[str, int]:
    """按总体比例把 ``sample_count`` 个名额分配到各分层。

    1. 样本量足以覆盖所有分层时，每层先保底 1 个名额。
    2. 剩余名额按各分层总体规模比例分配（最大余数法补齐小数部分）。
    3. 任何分层最多只能分到该层 Agent 数；容量不足的剩余名额继续分给其他分层。
    4. 同余数时按分层键升序，保证相同输入得到相同分配。
    """
    total = sum(sizes.values())
    if total <= 0:
        raise ValueError("分层总体为空，无法分配样本名额")
    count = min(sample_count, total)
    keys = sorted(sizes)
    allocation = {key: 0 for key in keys}
    if count <= 0:
        return allocation

    if count >= len(keys):
        for key in keys:
            allocation[key] = 1
    remaining = count - sum(allocation.values())

    while remaining > 0:
        open_keys = [key for key in keys if allocation[key] < sizes[key]]
        if not open_keys:
            break
        weight = sum(sizes[key] for key in open_keys)
        quotas = {key: remaining * sizes[key] / weight for key in open_keys}
        for key in open_keys:
            extra = min(int(quotas[key]), sizes[key] - allocation[key])
            allocation[key] += extra
            remaining -= extra
        if remaining <= 0:
            break
        # 余数补齐：小数部分大者优先，余数相同按分层键升序。
        for key in sorted(open_keys, key=lambda item: (-(quotas[item] % 1), item)):
            if remaining <= 0:
                break
            if allocation[key] < sizes[key]:
                allocation[key] += 1
                remaining -= 1

    if sum(allocation.values()) != count:
        raise RuntimeError("分层名额分配结果与样本数量不一致")
    return allocation

SAMPLE_SQL = """
WITH sampled AS (
    SELECT DISTINCT user_id
    FROM Profiles
    ORDER BY user_id
    LIMIT ?
),
profile_rows AS (
    SELECT
        user_id, gender, location, user_type, total_value, return_rate,
        ROW_NUMBER() OVER (PARTITION BY user_id ORDER BY created_at DESC) AS rn
    FROM Profiles
),
strategy_rows AS (
    SELECT
        CAST(user_id AS TEXT) AS user_id,
        strategy,
        ROW_NUMBER() OVER (PARTITION BY CAST(user_id AS TEXT) ORDER BY rowid ASC) AS rn
    FROM Strategy
)
SELECT
    p.user_id      AS user_id,
    p.gender       AS gender,
    p.location     AS location,
    p.user_type    AS user_type,
    p.total_value  AS total_value,
    p.return_rate  AS return_rate,
    COALESCE(s.strategy, '未知') AS strategy
FROM sampled x
JOIN profile_rows p ON p.user_id = x.user_id AND p.rn = 1
LEFT JOIN strategy_rows s ON s.user_id = p.user_id AND s.rn = 1
ORDER BY p.user_id
"""


class AgentSampleService:
    """Expose the deterministic Agent prefix used by the next experiment."""

    def __init__(self, settings: Settings, store: ReadOnlyStore | None = None):
        self.settings = settings
        self.store = store or ReadOnlyStore(settings)

    def seed_database(self) -> Path:
        return self.store.local(self.settings.data_path("sys_1000.db"))

    def sample(self, user_count: int) -> dict[str, Any]:
        """Return the first ``user_count`` users exactly as a run would select them."""
        database = self.seed_database()
        if not database.is_file():
            raise ValueError("种子数据库 data/sys_1000.db 不可用")

        available = int(self.store.scalar(database, "SELECT count(DISTINCT user_id) FROM Profiles") or 0)
        if not 1 <= user_count <= available:
            raise ValueError(f"user_count 必须在 1 到 {available} 之间，当前为 {user_count}")

        rows = self.store.rows(database, SAMPLE_SQL, (user_count,))
        agents = [
            {
                "user_id": str(row["user_id"]),
                "strategy": row["strategy"],
                "gender": row["gender"],
                "location": row["location"],
                "user_type": row["user_type"],
                "total_value": row["total_value"],
                "return_rate": row["return_rate"],
            }
            for row in rows
        ]

        strategy_counts: dict[str, int] = {}
        for agent in agents:
            strategy_counts[agent["strategy"]] = strategy_counts.get(agent["strategy"], 0) + 1

        return {
            "source": "data/sys_1000.db",
            "selection_rule": SELECTION_RULE,
            "selection_note": SELECTION_NOTE,
            "requested_count": user_count,
            "selected_count": len(agents),
            "available_count": available,
            "strategy_summary": strategy_counts,
            "agents": agents,
        }

    # -- calibration sampling --------------------------------------------

    def population(self, user_count: int) -> dict[str, Any]:
        """目标正式实验实际使用的 Agent 集合（按 user_id 升序取前 N 个）。"""
        database = self.seed_database()
        if not database.is_file():
            raise ValueError("种子数据库 data/sys_1000.db 不可用")
        self._require_schema(database)

        available = int(
            self.store.scalar(database, "SELECT count(DISTINCT user_id) FROM Profiles")
            or 0
        )
        if not 1 <= user_count <= available:
            raise ValueError(
                f"正式实验 user_count 必须在 1 到 {available} 之间，当前为 {user_count}"
            )
        try:
            rows = self.store.rows(database, POPULATION_SQL, (user_count,))
        except sqlite3.Error as error:
            raise ValueError(f"读取 Agent 总体失败：{error}") from error

        agents = [
            {
                "user_id": str(row["user_id"]),
                "strategy": row["strategy"],
                "user_type": row["user_type"],
            }
            for row in rows
        ]
        if len(agents) != user_count:
            raise ValueError(
                f"Agent 总体不完整：期望 {user_count} 个，实际 {len(agents)} 个"
            )
        return {
            "database": "data/sys_1000.db",
            "selection_rule": SELECTION_RULE,
            "requested_user_count": user_count,
            "selected_count": len(agents),
            "available_count": available,
            "agents": agents,
        }

    def sample_agents(
        self,
        *,
        user_count: int,
        sample_count: int,
        rule: str = "stratified",
        random_seed: int,
    ) -> dict[str, Any]:
        """从目标实验的 Agent 总体中抽取校准样本并给出来源分布。"""
        population = self.population(user_count)
        agents = population.pop("agents")
        if not 1 <= sample_count <= len(agents):
            raise ValueError(
                f"sample_count 必须在 1 到 {len(agents)}（目标实验 Agent 数）之间，当前为 {sample_count}"
            )

        strata = self._strata(agents)
        sizes = {key: len(group["user_ids"]) for key, group in strata.items()}

        if rule == "user_id_prefix":
            selected = [agent["user_id"] for agent in agents][:sample_count]
        elif rule == "stratified":
            allocation = allocate_strata(sizes, sample_count)
            chosen: list[str] = []
            for key in sorted(allocation):
                if allocation[key]:
                    chosen.extend(
                        self._pick(strata[key]["user_ids"], allocation[key], random_seed, key)
                    )
            selected = sorted(chosen)
        else:
            raise ValueError(f"不支持的抽样规则 {rule}")

        distribution = self._distribution(strata, selected)
        self._validate_sample(
            selected, [agent["user_id"] for agent in agents], sample_count, distribution
        )
        return {
            "population": population,
            "sample": {
                "rule": rule,
                "random_seed": int(random_seed),
                "requested_count": sample_count,
                "selected_count": len(selected),
                "user_ids": selected,
                "strata": distribution,
                "unrecognized": self._unrecognized(strata, agents),
                "note": (
                    "分层字段：strategy × user_type；空值或非预期类别按原值保留为独立分层，"
                    "不静默丢弃。user_id_prefix 不做随机抽取，不受 random_seed 影响。"
                ),
            },
        }

    def _require_schema(self, database: Path) -> None:
        """Fail loudly instead of producing a sample from an unexpected schema."""
        try:
            tables = {
                row["name"]
                for row in self.store.rows(
                    database, "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            profile_columns = {
                row["name"]
                for row in self.store.rows(database, "PRAGMA table_info(Profiles)")
            }
            strategy_columns = {
                row["name"]
                for row in self.store.rows(database, "PRAGMA table_info(Strategy)")
            }
        except sqlite3.Error as error:
            raise ValueError(f"读取种子数据库结构失败：{error}") from error

        missing_tables = [name for name in ("Profiles", "Strategy") if name not in tables]
        if missing_tables:
            raise ValueError("种子数据库缺少数据表：" + "、".join(missing_tables))
        missing_columns = [
            name for name in ("user_id", "user_type", "created_at") if name not in profile_columns
        ]
        if missing_columns:
            raise ValueError("Profiles 表缺少必要字段：" + "、".join(missing_columns))
        if not {"user_id", "strategy"}.issubset(strategy_columns):
            raise ValueError("Strategy 表缺少必要字段：user_id、strategy")

    def _strata(self, agents: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        groups: dict[str, dict[str, Any]] = {}
        for agent in agents:
            strategy, strategy_known = _category(agent.get("strategy"), KNOWN_STRATEGIES)
            user_type, user_type_known = _category(agent.get("user_type"), KNOWN_USER_TYPES)
            key = f"{strategy} × {user_type}"
            group = groups.get(key)
            if group is None:
                group = groups[key] = {
                    "key": key,
                    "strategy": strategy,
                    "user_type": user_type,
                    "recognized": strategy_known and user_type_known,
                    "user_ids": [],
                }
            group["user_ids"].append(str(agent["user_id"]))
        for group in groups.values():
            group["user_ids"].sort()
        return groups

    @staticmethod
    def _pick(
        candidates: list[str], count: int, random_seed: int, key: str
    ) -> list[str]:
        """每层使用由种子与分层键派生的独立随机源，顺序稳定、互不干扰。"""
        digest = hashlib.sha256(f"{random_seed}:{key}".encode("utf-8")).digest()
        generator = random.Random(int.from_bytes(digest[:8], "big"))
        return sorted(generator.sample(sorted(candidates), count))

    @staticmethod
    def _distribution(
        strata: dict[str, dict[str, Any]], selected: list[str]
    ) -> list[dict[str, Any]]:
        total = sum(len(group["user_ids"]) for group in strata.values())
        picked = set(selected)
        items: list[dict[str, Any]] = []
        for key in sorted(strata):
            group = strata[key]
            chosen = [user_id for user_id in group["user_ids"] if user_id in picked]
            items.append(
                {
                    "key": key,
                    "strategy": group["strategy"],
                    "user_type": group["user_type"],
                    "recognized": group["recognized"],
                    "population_count": len(group["user_ids"]),
                    "population_ratio": round(len(group["user_ids"]) / total, 4) if total else 0.0,
                    "sample_count": len(chosen),
                    "sample_ratio": round(len(chosen) / len(selected), 4) if selected else 0.0,
                    "user_ids": chosen,
                }
            )
        return items

    @staticmethod
    def _unrecognized(
        strata: dict[str, dict[str, Any]], agents: list[dict[str, Any]]
    ) -> dict[str, Any]:
        blank_strategy = sum(
            1 for agent in agents if not str(agent.get("strategy") or "").strip()
        )
        blank_user_type = sum(
            1 for agent in agents if not str(agent.get("user_type") or "").strip()
        )
        keys = sorted(key for key, group in strata.items() if not group["recognized"])
        user_ids = sorted(
            {user_id for key in keys for user_id in strata[key]["user_ids"]}
        )
        return {
            "strata": keys,
            "agent_count": len(user_ids),
            "user_ids": user_ids,
            "blank_fields": {"strategy": blank_strategy, "user_type": blank_user_type},
            "note": "空值归入“未识别”，非预期类别按原值保留，均参与抽样并计入分层分布。",
        }

    @staticmethod
    def _validate_sample(
        selected: list[str],
        population_ids: list[str],
        requested: int,
        distribution: list[dict[str, Any]],
    ) -> None:
        if len(selected) != requested:
            raise RuntimeError(
                f"抽样结果数量不符：期望 {requested}，实际 {len(selected)}"
            )
        if len(set(selected)) != len(selected):
            raise RuntimeError("抽样结果存在重复 Agent")
        outside = sorted(set(selected) - set(population_ids))
        if outside:
            raise RuntimeError(f"抽样结果超出目标实验总体：{outside[:5]}")
        if sum(item["sample_count"] for item in distribution) != len(selected):
            raise RuntimeError("分层样本数之和与样本总数不一致")

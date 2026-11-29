"""Run one real first-day decision for one calibration Agent, in isolation.

This is the worker process behind the calibration warmup.  It is deliberately
separate from ``benchmark.single_agent``:

* it is started by :mod:`server.services.calibration_warmup` and writes one JSON
  result per Agent, so the control plane never imports pandas or ``simulation``;
* it records the model's own token usage (``prompt_tokens`` /
  ``completion_tokens``) instead of the single-Agent probe's coarser
  ``total_tokens``, and keeps missing usage as ``null`` rather than ``0``;
* it reports the exact decision profile it used, because a first-day probe is
  not the full formal-simulation cost.

Isolation is the same as the V1 probe: the whole decision runs on a temporary
copy of ``data/sys_1000.db``, ``simulation.engine`` is never started, no order is
matched, no post is written and no ``runs/<run_id>`` is touched.  The source
database hash is compared before and after the decision.

Decision logic is *not* duplicated: the real entry point
``PersonalizedStockTrader.input_info`` is called with the same first-day inputs
the formal run provides on day 1.

Run it from ``backend/``::

    python -m benchmark.calibration_worker --user-id 10039126898 \
        --date 2023-06-15 --output /tmp/result.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Must be set before importing simulation.trader.trading_agent: that module
# decides at import time whether to load the legacy embedding index.  The parent
# process passes its configured data directory; the defaults keep a direct CLI
# invocation working exactly like the V1 probe.
os.environ.setdefault("TWINMARKET_DATA_DIR", str(BACKEND_DIR / "data"))
os.environ.setdefault("TWINMARKET_MARKET_SNAPSHOT_ID", "calibration-warmup")

import networkx as nx
import pandas as pd
import yaml

from simulation.agent import BaseAgent
from simulation.stores.UserDB import get_user_profile
from simulation.trader.trading_agent import PersonalizedStockTrader

DEFAULT_CONFIG = BACKEND_DIR / "config" / "api.yaml"

# The decision profile this worker really uses.  The service copies it into the
# calibration record so a reader never has to infer it from the code.
EXECUTION_PROFILE: dict[str, Any] = {
    "is_first_day": True,
    "is_trading_day": True,
    "force_activate": True,
    "is_top_user": False,
    "is_random_trader": False,
    "news_enabled": False,
    "forum_enabled": False,
}

EXECUTION_PROFILE_NOTE = (
    "首日路径：强制激活（is_activate_user=True）、非 top 用户（不读全体新闻）、"
    "非 random trader、无论坛交互、day_1st=True；不启动撮合、论坛落库与 checkpoint。"
    "正式实验按 activate_prob 激活、top 用户读新闻、非首日参与论坛并每日撮合，"
    "因此该耗时只代表此路径，不能当作完整正式实验单日成本。"
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _api_secrets(config_path: Path) -> list[str]:
    """Read configured key values only to redact them from persisted messages."""
    try:
        config = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return []
    values = config.get("api_key") or []
    if isinstance(values, str):
        values = [values]
    return [str(value) for value in values if value and len(str(value)) >= 4]


def redact(text: Any, secrets: list[str]) -> str:
    result = str(text)
    for secret in secrets:
        result = result.replace(secret, "***")
    return result


def list_user_ids(db_path: Path) -> list[str]:
    """Mirror the formal selection order: Profiles.user_id ascending."""
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as connection:
        return [
            str(row[0])
            for row in connection.execute(
                "SELECT DISTINCT user_id FROM Profiles ORDER BY user_id"
            )
        ]


def load_strategy(db_path: Path, user_id: str) -> str:
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as connection:
        row = connection.execute(
            "SELECT strategy FROM Strategy WHERE CAST(user_id AS TEXT) = ? ORDER BY rowid LIMIT 1",
            (user_id,),
        ).fetchone()
    if row is None:
        raise ValueError(f"Strategy 表中找不到 user_id={user_id}")
    return str(row[0])


def load_stock_data(db_path: Path) -> pd.DataFrame:
    with sqlite3.connect(db_path) as connection:
        frame = pd.read_sql_query("SELECT * FROM StockData;", connection)
    frame["date"] = pd.to_datetime(frame["date"])
    return frame


def load_belief(data_dir: Path, user_id: str) -> str | None:
    path = data_dir / "belief" / "belief_1000_0129.csv"
    if not path.is_file():
        return None
    frame = pd.read_csv(path)
    if "user_id" not in frame.columns or "belief" not in frame.columns:
        return None
    matches = frame.loc[frame["user_id"].astype(str) == user_id, "belief"]
    return None if matches.empty else str(matches.iloc[0])


class LlmUsageRecorder:
    """Record every logical model request and the usage the service returned.

    ``BaseAgent.get_response`` only forwards ``total_tokens`` and defaults a
    missing value to ``0``, which would turn "the service did not report usage"
    into a fake measurement.  Wrapping the private ``__call_api`` keeps the raw
    response, so ``prompt_tokens`` / ``completion_tokens`` stay ``None`` when the
    provider omits them.

    Like :class:`benchmark.timing.LlmCallTimer` this is a temporary method patch;
    it is installed only around a single Agent's decision inside its own worker
    process, so there is no shared state to race with.
    """

    METHOD = "_BaseAgent__call_api"

    def __init__(self, agent_cls: type = BaseAgent):
        self.agent_cls = agent_cls
        self.calls: list[dict[str, Any]] = []
        self._original: Any = None

    def install(self) -> "LlmUsageRecorder":
        self._original = getattr(self.agent_cls, self.METHOD)
        original = self._original
        calls = self.calls

        def wrapper(agent, *args, **kwargs):
            started = time.perf_counter()
            caller = sys._getframe(1).f_code.co_name
            try:
                response = original(agent, *args, **kwargs)
            except Exception as error:
                calls.append(
                    {
                        "caller": caller,
                        "status": "failed",
                        "error": f"{type(error).__name__}: {error}",
                        "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                        "prompt_tokens": None,
                        "completion_tokens": None,
                        "total_tokens": None,
                    }
                )
                raise
            usage = getattr(response, "usage", None)
            calls.append(
                {
                    "caller": caller,
                    "status": "ok",
                    "error": None,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                    "prompt_tokens": getattr(usage, "prompt_tokens", None),
                    "completion_tokens": getattr(usage, "completion_tokens", None),
                    "total_tokens": getattr(usage, "total_tokens", None),
                }
            )
            return response

        setattr(self.agent_cls, self.METHOD, wrapper)
        return self

    def uninstall(self) -> None:
        if self._original is not None:
            setattr(self.agent_cls, self.METHOD, self._original)
            self._original = None

    def summary(self) -> dict[str, Any]:
        failed = [call for call in self.calls if call["status"] == "failed"]
        return {
            "llm_calls": len(self.calls),
            "llm_failed_calls": len(failed),
            "llm_errors": [call["error"] for call in failed],
            "prompt_tokens": _sum_tokens(self.calls, "prompt_tokens"),
            "completion_tokens": _sum_tokens(self.calls, "completion_tokens"),
            "total_tokens": _sum_tokens(self.calls, "total_tokens"),
            "tokens_complete": bool(self.calls)
            and all(
                call["prompt_tokens"] is not None and call["completion_tokens"] is not None
                for call in self.calls
            ),
        }


def _sum_tokens(calls: list[dict[str, Any]], key: str) -> int | None:
    """Sum reported values, or ``None`` when the provider never reported any."""
    values = [call[key] for call in calls if call.get(key) is not None]
    return sum(int(value) for value in values) if values else None


def run(spec: dict[str, Any]) -> dict[str, Any]:
    """Execute exactly one first-day decision and return a serialisable result."""
    user_id = str(spec["user_id"])
    date = str(spec["date"])
    seed_db = Path(spec["seed_db"])
    config_path = Path(spec["config_path"])
    data_dir = Path(os.environ.get("TWINMARKET_DATA_DIR", BACKEND_DIR / "data"))
    secrets = _api_secrets(config_path)

    started_at = datetime.now()
    started = time.perf_counter()
    result: dict[str, Any] = {
        "user_id": user_id,
        "status": "failed",
        "started_at": started_at.isoformat(timespec="milliseconds"),
        "ended_at": None,
        "duration_ms": None,
        "agent_duration_ms": None,
        "llm_calls": None,
        "llm_failed_calls": None,
        "llm_errors": [],
        "prompt_tokens": None,
        "completion_tokens": None,
        "total_tokens": None,
        "tokens_complete": False,
        "decision": None,
        "model": {
            "model_name": spec.get("model_name"),
            "fingerprint": spec.get("model_fingerprint"),
        },
        "execution_profile": dict(
            EXECUTION_PROFILE,
            calibration_date=date,
            note=EXECUTION_PROFILE_NOTE,
        ),
        "isolation": {},
        "error": None,
    }
    recorder: LlmUsageRecorder | None = None
    before_hash: str | None = None
    after_hash: str | None = None
    try:
        if not seed_db.is_file():
            raise ValueError(f"种子数据库不存在: {seed_db}")
        if not config_path.is_file():
            raise ValueError(f"模型配置文件不存在: {config_path}")

        user_ids = list_user_ids(seed_db)
        if user_id not in user_ids:
            raise ValueError(f"user_id={user_id} 不在种子库 Profiles 中")
        rank = user_ids.index(user_id) + 1
        user_count = spec.get("user_count")
        if user_count is not None and rank > int(user_count):
            raise ValueError(
                f"user_id={user_id} 按 user_id 升序排第 {rank} 位，不在前 {user_count} 个目标实验 Agent 内"
            )

        current_date = pd.Timestamp(date).normalize()
        previous_date = (current_date - timedelta(days=1)).strftime("%Y-%m-%d 00:00:00")
        before_hash = _sha256(seed_db)

        with tempfile.TemporaryDirectory(prefix="twinmarket_calibration_") as temp_dir:
            prep_started = time.perf_counter()
            probe_db = Path(temp_dir) / "sys_1000_warmup.db"
            shutil.copy2(seed_db, probe_db)

            profile = get_user_profile(
                db_path=str(probe_db), user_id=user_id, created_at=previous_date
            )
            if not profile:
                raise ValueError(
                    f"种子库中找不到 user_id={user_id} 在 {previous_date} 的画像；"
                    "请确认校准日期比种子账户快照日期晚一天"
                )

            strategy = load_strategy(probe_db, user_id)
            stock_data = load_stock_data(probe_db)
            stock_ids = (
                list(profile["cur_positions"].keys())
                if profile.get("cur_positions")
                else []
            )
            belief = load_belief(data_dir, user_id)

            # First day has no social history: an empty graph is truthful instead
            # of a simulated one, and the Agent keeps the common non-top path.
            graph = nx.Graph()
            graph.add_node(user_id)
            preparation_seconds = time.perf_counter() - prep_started

            init_started = time.perf_counter()
            agent = PersonalizedStockTrader(
                user_profile=profile,
                user_graph=graph,
                df_stock=stock_data,
                forum_db_path=None,
                user_db_path=str(probe_db),
                import_news=[],
                user_strategy=strategy,
                is_trading_day=True,
                is_top_user=False,
                log_dir=str(Path(temp_dir) / "logs"),
                is_random_trader=False,
                config_path=str(config_path),
                is_activate_user=True,
                belief=belief,
            )
            init_seconds = time.perf_counter() - init_started

            recorder = LlmUsageRecorder().install()
            try:
                decision_started = time.perf_counter()
                forum_args, returned_user, decision_result, post_args, conversation = (
                    agent.input_info(
                        stock_codes=stock_ids,
                        current_date=current_date,
                        debug=False,
                        day_1st=True,
                    )
                )
                decision_seconds = time.perf_counter() - decision_started
            finally:
                recorder.uninstall()

        usage = recorder.summary()
        result.update(
            {
                "llm_calls": usage["llm_calls"],
                "llm_failed_calls": usage["llm_failed_calls"],
                "llm_errors": [redact(item, secrets) for item in usage["llm_errors"]],
                "prompt_tokens": usage["prompt_tokens"],
                "completion_tokens": usage["completion_tokens"],
                "total_tokens": usage["total_tokens"],
                "tokens_complete": usage["tokens_complete"],
                "decision": {
                    "returned_user_id": str(returned_user),
                    "stock_decisions": len(
                        (decision_result or {}).get("stock_decisions", {})
                        if isinstance(decision_result, dict)
                        else {}
                    ),
                    "forum_args": forum_args,
                    "post_args": post_args,
                    "conversation_messages": len(conversation or []),
                },
                "timing": {
                    "preparation_ms": round(preparation_seconds * 1000, 2),
                    "agent_init_ms": round(init_seconds * 1000, 2),
                    "decision_ms": round(decision_seconds * 1000, 2),
                },
            }
        )
        if not isinstance(decision_result, dict):
            raise ValueError("Agent 未返回可解析的决策结果")
        if usage["llm_failed_calls"]:
            result["error"] = {
                "type": "LlmCallFailed",
                "message": "存在失败的 LLM 调用，决策结果不计为成功",
            }
        else:
            result["status"] = "succeeded"
    except Exception as error:
        result["status"] = "failed"
        result["error"] = {
            "type": type(error).__name__,
            "message": redact(str(error), secrets),
        }
    finally:
        if recorder is not None:
            recorder.uninstall()
        if recorder is not None and result["llm_calls"] is None:
            usage = recorder.summary()
            result.update(
                {
                    "llm_calls": usage["llm_calls"],
                    "llm_failed_calls": usage["llm_failed_calls"],
                    "llm_errors": [redact(item, secrets) for item in usage["llm_errors"]],
                    "prompt_tokens": usage["prompt_tokens"],
                    "completion_tokens": usage["completion_tokens"],
                    "total_tokens": usage["total_tokens"],
                    "tokens_complete": usage["tokens_complete"],
                }
            )
        if before_hash is not None:
            try:
                after_hash = _sha256(seed_db)
            except OSError:
                after_hash = None
        result["isolation"] = {
            "seed_db": str(seed_db),
            "seed_db_sha256_before": before_hash,
            "seed_db_sha256_after": after_hash,
            "seed_db_unchanged": before_hash is not None and before_hash == after_hash,
            "mode": "temp copy, no engine, no matching, no posts",
        }
        result["ended_at"] = datetime.now().isoformat(timespec="milliseconds")
        result["duration_ms"] = round((time.perf_counter() - started) * 1000, 2)
        # ``agent_duration_ms`` covers preparation + init + decision inside this
        # process; process start-up and JSON hand-off stay outside it.
        timing = result.get("timing") or {}
        if timing:
            result["agent_duration_ms"] = round(
                timing["preparation_ms"]
                + timing["agent_init_ms"]
                + timing["decision_ms"],
                2,
            )
    if result["error"] is not None:
        result["error"]["message"] = redact(result["error"]["message"], secrets)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="串行预热：在隔离环境中执行单个 Agent 的首日决策"
    )
    parser.add_argument("--user-id", required=True)
    parser.add_argument("--date", required=True, help="校准日期 YYYY-MM-DD")
    parser.add_argument("--seed-db", required=True, help="种子数据库路径（只读复制）")
    parser.add_argument(
        "--config-path",
        default=str(DEFAULT_CONFIG),
        help="模型配置路径，默认 backend/config/api.yaml",
    )
    parser.add_argument(
        "--user-count",
        type=int,
        default=None,
        help="目标正式实验的 user_count，用于校验该 Agent 位于正式总体内",
    )
    parser.add_argument("--model-name", default=None)
    parser.add_argument("--model-fingerprint", default=None)
    parser.add_argument("--output", required=True, help="单个 Agent 结果 JSON 路径")
    args = parser.parse_args(argv)

    spec = {
        "user_id": args.user_id,
        "date": args.date,
        "seed_db": args.seed_db,
        "config_path": args.config_path,
        "user_count": args.user_count,
        "model_name": args.model_name,
        "model_fingerprint": args.model_fingerprint,
    }
    try:
        result = run(spec)
    except Exception as error:  # a defect in run(); still leave a readable result
        result = {
            "user_id": str(args.user_id),
            "status": "failed",
            "error": {"type": type(error).__name__, "message": str(error)},
        }

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

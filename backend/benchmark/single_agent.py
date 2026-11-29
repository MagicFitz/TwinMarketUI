"""Run one real single-day decision for a single Agent, in isolation.

Why this file exists
--------------------
Formal runs go through ``simulation.engine``, which also builds the social
graph, runs every Agent in a thread pool, matches orders and writes run
artifacts.  For a quick "is my model configured correctly and can one Agent
finish a decision?" check that whole machinery is unnecessary and costly.

This probe therefore:

* reuses the real decision entry point ``PersonalizedStockTrader.input_info``
  (no duplicated decision logic);
* prepares only the inputs a first-day Agent needs;
* works on a temporary copy of ``data/sys_1000.db``;
* never starts ``simulation``, never matches orders, never writes posts,
  never touches an existing run directory.

What is deliberately *not* done here: timing statistics, batch execution,
result aggregation, HTTP endpoints or UI.  Those belong to later tasks.

Run it from ``backend/``::

    python -m benchmark.single_agent --user-id 10039126898 --date 2023-06-15

Model configuration is read from ``backend/config/api.yaml`` by default ---
the same file the Studio settings page writes --- so no separate model
configuration is introduced.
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
# decides at import time whether to load the legacy embedding index.  Pointing
# DATA_DIR at backend/data keeps relative CSV paths stable, and the snapshot
# marker makes it use EmptyNewsIndex (no retrieval index, no embedding client).
os.environ["TWINMARKET_DATA_DIR"] = str(BACKEND_DIR / "data")
os.environ.setdefault("TWINMARKET_MARKET_SNAPSHOT_ID", "single-agent-probe")

import networkx as nx
import pandas as pd
import yaml

from benchmark.task_store import TaskStore
from benchmark.timing import LlmCallTimer, StageTimer
from simulation.agent import BaseAgent
from simulation.stores.UserDB import get_user_profile
from simulation.trader.trading_agent import PersonalizedStockTrader

SEED_DB = BACKEND_DIR / "data" / "sys_1000.db"
DEFAULT_CONFIG = BACKEND_DIR / "config" / "api.yaml"
BELIEF_CSV = BACKEND_DIR / "data" / "belief" / "belief_1000_0129.csv"
DEFAULT_OUTPUT_DIR = BACKEND_DIR / "runs" / "_benchmark" / "single_agent"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def list_user_ids(db_path: Path) -> list[str]:
    """Mirror the formal selection order: Profiles.user_id ascending."""
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as connection:
        return [str(row[0]) for row in connection.execute("SELECT DISTINCT user_id FROM Profiles ORDER BY user_id")]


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


def load_belief(user_id: str) -> str | None:
    if not BELIEF_CSV.is_file():
        return None
    frame = pd.read_csv(BELIEF_CSV)
    if "user_id" not in frame.columns or "belief" not in frame.columns:
        return None
    matches = frame.loc[frame["user_id"].astype(str) == user_id, "belief"]
    return None if matches.empty else str(matches.iloc[0])


def describe_config(path: Path) -> dict[str, Any]:
    """Report which model the probe will use, without exposing the key."""
    config = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    keys = config.get("api_key") or []
    if isinstance(keys, str):
        keys = [keys]
    return {
        "path": str(path),
        "model_name": config.get("model_name"),
        "base_url": config.get("base_url"),
        "api_key_configured": any(str(key).strip() for key in keys if key is not None),
        "timeout": config.get("timeout", 120),
    }


def create_task(
    user_id: str,
    date: str,
    config_path: Path,
    user_count: int | None = None,
    debug: bool = False,
) -> dict[str, Any]:
    """Persist a ``running`` task before any work starts."""
    model = None
    try:
        model = describe_config(config_path)
    except Exception:
        # A broken/missing config is recorded as a task failure by execute_task.
        model = None
    return TaskStore().create(
        user_id=user_id,
        date=date,
        config_path=config_path,
        user_count=user_count,
        debug=debug,
        model=model,
    )


def execute_task(
    task_id: str,
    *,
    user_id: str,
    date: str,
    config_path: Path,
    output_dir: Path,
    user_count: int | None = None,
    debug: bool = False,
) -> dict[str, Any]:
    """Run one probe for an existing task and record success or failure."""
    store = TaskStore()
    started = time.perf_counter()
    try:
        report = _run_probe(
            user_id=user_id,
            date=date,
            config_path=config_path,
            output_dir=output_dir,
            user_count=user_count,
            debug=debug,
            task_id=task_id,
        )
    except Exception as error:
        store.fail(task_id, error=error, duration_ms=(time.perf_counter() - started) * 1000)
        raise
    store.succeed(task_id, report=report, duration_ms=(time.perf_counter() - started) * 1000)
    return report


def run_probe(
    user_id: str,
    date: str,
    config_path: Path,
    output_dir: Path,
    user_count: int | None = None,
    debug: bool = False,
) -> dict[str, Any]:
    """Run one probe and persist its lifecycle as a benchmark task."""
    task = create_task(
        user_id=user_id,
        date=date,
        config_path=config_path,
        user_count=user_count,
        debug=debug,
    )
    return execute_task(
        task["task_id"],
        user_id=user_id,
        date=date,
        config_path=config_path,
        output_dir=output_dir,
        user_count=user_count,
        debug=debug,
    )


def _run_probe(
    user_id: str,
    date: str,
    config_path: Path,
    output_dir: Path,
    user_count: int | None = None,
    debug: bool = False,
    task_id: str = "",
) -> dict[str, Any]:
    """Execute exactly one decision and return a JSON-serialisable report."""
    if not SEED_DB.is_file():
        raise ValueError(f"种子数据库不存在: {SEED_DB}")
    if not config_path.is_file():
        raise ValueError(f"模型配置文件不存在: {config_path}")

    user_ids = list_user_ids(SEED_DB)
    if user_id not in user_ids:
        raise ValueError(f"user_id={user_id} 不在种子库 Profiles 中")
    rank = user_ids.index(user_id) + 1
    prefix_size = user_count if user_count is not None else 10
    in_prefix = rank <= prefix_size
    if user_count is not None and not in_prefix:
        raise ValueError(
            f"user_id={user_id} 按 user_id 升序排第 {rank} 位，不在前 {user_count} 个正式实验样本内"
        )

    current_date = pd.Timestamp(date).normalize()
    previous_date = (current_date - timedelta(days=1)).strftime("%Y-%m-%d 00:00:00")
    before_hash = _sha256(SEED_DB)

    probe_started_at = datetime.now()
    probe_started = time.perf_counter()
    stage_timer = StageTimer(PersonalizedStockTrader).install()
    llm_timer = LlmCallTimer(BaseAgent).install()
    try:
        with tempfile.TemporaryDirectory(prefix="twinmarket_probe_") as temp_dir:
            prep_started = time.perf_counter()
            probe_db = Path(temp_dir) / "sys_1000_probe.db"
            shutil.copy2(SEED_DB, probe_db)

            profile = get_user_profile(db_path=str(probe_db), user_id=user_id, created_at=previous_date)
            if not profile:
                raise ValueError(
                    f"种子库中找不到 user_id={user_id} 在 {previous_date} 的画像；"
                    "请确认 --date 比种子账户快照日期晚一天（默认快照为 2023-06-14）"
                )

            strategy = load_strategy(probe_db, user_id)
            stock_data = load_stock_data(probe_db)
            stock_ids = list(profile["cur_positions"].keys()) if profile.get("cur_positions") else []
            belief = load_belief(user_id)

            # A first-day probe has no social history yet, so an empty graph is
            # truthful rather than simulated.  The Agent stays "non-top" and is not
            # converted into a random technical trader, which is the common path in
            # a formal run.
            graph = nx.Graph()
            graph.add_node(user_id)
            input_preparation_seconds = time.perf_counter() - prep_started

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
            agent_init_seconds = time.perf_counter() - init_started

            decision_started = time.perf_counter()
            forum_args, returned_user, decision_result, post_args, conversation = agent.input_info(
                stock_codes=stock_ids,
                current_date=current_date,
                debug=debug,
                day_1st=True,
            )
            decision_seconds = time.perf_counter() - decision_started
    finally:
        stage_timer.uninstall()
        llm_timer.uninstall()

    total_seconds = time.perf_counter() - probe_started
    after_hash = _sha256(SEED_DB)

    stage_summary = stage_timer.summary()
    measured_seconds = sum(item["total_ms"] for item in stage_summary.values()) / 1000
    # Residual of input_info that no instrumented method covers: prompt
    # assembly, conversation history and the loop bookkeeping in between.
    context_build_seconds = max(0.0, decision_seconds - measured_seconds)
    llm_summary = llm_timer.summary()
    total_ms = round(total_seconds * 1000, 2)
    non_llm_ms = round(max(0.0, total_ms - llm_summary["total_ms"]), 2)

    report = {
        "probe": "single_agent_single_day",
        "task_id": task_id,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "user": {
            "user_id": user_id,
            "strategy": strategy,
            "date": current_date.strftime("%Y-%m-%d"),
            "profile_created_at": profile.get("created_at"),
            "selection_rank": rank,
            "in_default_prefix": in_prefix,
            "is_trading_day": True,
            "day_1st": True,
            "is_top_user": False,
            "is_random_trader": False,
            "initial_positions": stock_ids,
        },
        "model": {
            **describe_config(config_path),
            "calls": llm_summary["calls"],
            "errors": [
                call["error"]
                for call in llm_summary["calls_detail"]
                if call["status"] == "failed"
            ],
        },
        "timing": {
            "started_at": probe_started_at.isoformat(timespec="milliseconds"),
            "finished_at": datetime.now().isoformat(timespec="milliseconds"),
            "total_ms": total_ms,
            "input_preparation_ms": round(input_preparation_seconds * 1000, 2),
            "agent_init_ms": round(agent_init_seconds * 1000, 2),
            "decision_ms": round(decision_seconds * 1000, 2),
            "stages": stage_summary,
            "groups": {
                "agent_init": {"total_ms": round(agent_init_seconds * 1000, 2), "calls": 1},
                "context_build": {"total_ms": round(context_build_seconds * 1000, 2), "calls": 1},
                **stage_timer.group_summary(),
            },
            "llm": llm_summary,
            "llm_ms": llm_summary["total_ms"],
            "non_llm_ms": non_llm_ms,
            "llm_share_pct": round(llm_summary["total_ms"] / total_ms * 100, 2) if total_ms else None,
        },
        "result": {
            "returned_user_id": str(returned_user),
            "decision": decision_result,
            "forum": forum_args,
            "post": post_args,
            "conversation_history": conversation,
        },
        "isolation": {
            "seed_db": str(SEED_DB),
            "seed_db_sha256_before": before_hash,
            "seed_db_sha256_after": after_hash,
            "seed_db_unchanged": before_hash == after_hash,
            "mode": "temp copy, no engine, no matching, no posts",
        },
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    output_path = output_dir / f"{stamp}_{user_id}.json"
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    report["output_path"] = str(output_path)
    return report


def _summarise(report: dict[str, Any]) -> str:
    decision = report["result"]["decision"] or {}
    stocks = decision.get("stock_decisions", {}) if isinstance(decision, dict) else {}
    actions = [item.get("action") for item in stocks.values() if isinstance(item, dict)]
    timing = report["timing"]
    groups = timing["groups"]
    lines = [
        f"user_id        : {report['user']['user_id']}",
        f"strategy       : {report['user']['strategy']}",
        f"date           : {report['user']['date']}",
        f"model          : {report['model']['model_name']} @ {report['model']['base_url']}",
        f"api key        : {'configured' if report['model']['api_key_configured'] else 'missing'}",
        f"llm calls      : {report['model']['calls']} (errors: {len(report['model']['errors'])})",
        f"decided assets : {len(stocks)} ({', '.join(str(a) for a in actions) if actions else 'none'})",
        f"conversation   : {len(report['result']['conversation_history'] or [])} messages",
        f"total time     : {timing['total_ms']:.2f} ms",
        f"  input prep   : {timing['input_preparation_ms']:.2f} ms",
        f"  agent init   : {groups['agent_init']['total_ms']:.2f} ms",
        f"  context build: {groups['context_build']['total_ms']:.2f} ms",
        f"  analysis     : {groups['analysis_and_decision']['total_ms']:.2f} ms",
        f"  decision out : {groups['decision_processing']['total_ms']:.2f} ms",
        f"  post         : {groups['post_interaction']['total_ms']:.2f} ms",
        f"llm vs non-llm : {timing['llm_ms']:.2f} ms / {timing['non_llm_ms']:.2f} ms "
        f"(llm {timing['llm_share_pct']}%)",
        f"seed unchanged : {report['isolation']['seed_db_unchanged']}",
        f"output         : {report['output_path']}",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="运行单个 Agent 的单日决策探测（隔离、不启动整场仿真）")
    parser.add_argument("--user-id", required=True, help="种子库中的 user_id")
    parser.add_argument("--date", default="2023-06-15", help="探测日期，默认 2023-06-15")
    parser.add_argument(
        "--user-count",
        type=int,
        default=None,
        help="可选：校验该 user_id 是否位于正式实验按 user_id 升序的前 N 个样本中",
    )
    parser.add_argument(
        "--config-path",
        default=str(DEFAULT_CONFIG),
        help="模型配置路径，默认 backend/config/api.yaml（与前端设置页同一文件）",
    )
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR), help="报告输出目录")
    parser.add_argument("--debug", action="store_true", help="透传到 Agent 的 debug 参数")
    parser.add_argument(
        "--task-id",
        default=None,
        help="可选：在已创建的任务记录上执行（供后台 API 调用），不再新建任务",
    )
    args = parser.parse_args(argv)

    try:
        if args.task_id:
            report = execute_task(
                args.task_id,
                user_id=str(args.user_id),
                date=args.date,
                config_path=Path(args.config_path).expanduser(),
                output_dir=Path(args.output_dir),
                user_count=args.user_count,
                debug=args.debug,
            )
        else:
            report = run_probe(
                user_id=str(args.user_id),
                date=args.date,
                config_path=Path(args.config_path).expanduser(),
                output_dir=Path(args.output_dir),
                user_count=args.user_count,
                debug=args.debug,
            )
    except Exception as exc:
        print(f"[probe] 失败: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    print(_summarise(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

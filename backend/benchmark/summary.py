"""Read-only summaries and comparisons over persisted benchmark tasks.

All numbers are taken from the ``timing`` block written by
``benchmark.timing``; nothing here re-measures or re-runs an Agent.  A task
without timing (failed/running) still contributes to status counts but never
to success-only performance statistics.
"""
from __future__ import annotations

from typing import Any, Iterable

# Canonical order used when aligning stages across compared tasks.
STAGE_ORDER = (
    "perception",
    "context_retrieval",
    "belief_update",
    "stock_selection",
    "data_collection",
    "final_decision",
    "decision_processing",
    "post_interaction",
)

# context_build is the residual of decision_ms after the measured stages, so it
# must stay labelled as such instead of posing as a directly measured stage.
RESIDUAL_GROUPS = {"context_build"}


def _round(value: Any) -> float | None:
    return None if value is None else round(float(value), 2)


def _share(value: Any, denominator: Any) -> float | None:
    if value is None or not denominator:
        return None
    return round(float(value) / float(denominator) * 100, 2)


def _request(record: dict[str, Any]) -> dict[str, Any]:
    return record.get("request") or {}


def _user(record: dict[str, Any]) -> dict[str, Any]:
    return record.get("user") or {}


def _model(record: dict[str, Any]) -> dict[str, Any]:
    return record.get("model") or {}


def _metrics_available(record: dict[str, Any]) -> bool:
    return bool(record.get("timing"))


def _identity(record: dict[str, Any]) -> dict[str, Any]:
    request, user, model = _request(record), _user(record), _model(record)
    return {
        "task_id": record.get("task_id"),
        "status": record.get("status"),
        "user_id": request.get("user_id") or user.get("user_id"),
        "date": request.get("date") or user.get("date"),
        "strategy": record.get("strategy") or user.get("strategy"),
        "model_name": model.get("model_name"),
        "created_at": record.get("created_at"),
        "finished_at": record.get("finished_at"),
        "duration_ms": _round(record.get("duration_ms")),
        "report_path": record.get("report_path"),
    }


def _stages(timing: dict[str, Any]) -> dict[str, dict[str, Any]]:
    decision_ms = timing.get("decision_ms")
    stages = timing.get("stages") or {}
    return {
        name: {
            "calls": item.get("calls"),
            "total_ms": _round(item.get("total_ms")),
            "share_of_decision_pct": _share(item.get("total_ms"), decision_ms),
            "share_basis": "decision_ms",
            "residual": False,
        }
        for name, item in stages.items()
    }


def _groups(timing: dict[str, Any]) -> dict[str, dict[str, Any]]:
    decision_ms = timing.get("decision_ms")
    total_ms = timing.get("total_ms")
    groups = timing.get("groups") or {}
    result: dict[str, dict[str, Any]] = {}
    for name, item in groups.items():
        residual = name in RESIDUAL_GROUPS
        basis = "decision_ms" if residual or name != "agent_init" else "total_ms"
        denominator = decision_ms if basis == "decision_ms" else total_ms
        result[name] = {
            "calls": item.get("calls"),
            "total_ms": _round(item.get("total_ms")),
            "share_pct": _share(item.get("total_ms"), denominator),
            "share_basis": basis,
            "residual": residual,
        }
    return result


def summarise_task(record: dict[str, Any]) -> dict[str, Any]:
    """Return the single-task performance summary."""
    timing = record.get("timing") or {}
    llm = timing.get("llm") or {}
    summary = _identity(record)
    summary["error"] = record.get("error")
    summary["metrics_available"] = _metrics_available(record)
    if not summary["metrics_available"]:
        summary.update(
            {
                "total_ms": None,
                "decision_ms": None,
                "input_preparation_ms": None,
                "llm": None,
                "non_llm_ms": None,
                "stages": {},
                "groups": {},
            }
        )
        return summary

    summary.update(
        {
            "total_ms": _round(timing.get("total_ms")),
            "decision_ms": _round(timing.get("decision_ms")),
            "input_preparation_ms": _round(timing.get("input_preparation_ms")),
            "llm": {
                "calls": llm.get("calls"),
                "succeeded": llm.get("succeeded"),
                "failed": llm.get("failed"),
                "total_ms": _round(timing.get("llm_ms", llm.get("total_ms"))),
                "share_pct": _round(timing.get("llm_share_pct")),
            },
            "non_llm_ms": _round(timing.get("non_llm_ms")),
            "stages": _stages(timing),
            "groups": _groups(timing),
        }
    )
    return summary


def list_item(record: dict[str, Any]) -> dict[str, Any]:
    """Compact row for the paginated task list."""
    timing = record.get("timing") or {}
    llm = timing.get("llm") or {}
    error = record.get("error") or {}
    return {
        **_identity(record),
        "total_ms": _round(timing.get("total_ms")),
        "llm_calls": llm.get("calls"),
        "llm_failed": llm.get("failed"),
        "error_message": error.get("message"),
    }


def matches(
    record: dict[str, Any],
    *,
    status: str | None = None,
    user_id: str | None = None,
    strategy: str | None = None,
    model_name: str | None = None,
) -> bool:
    identity = _identity(record)
    return (
        (status is None or identity["status"] == status)
        and (user_id is None or identity["user_id"] == user_id)
        and (strategy is None or identity["strategy"] == strategy)
        and (model_name is None or identity["model_name"] == model_name)
    )


def _stats(values: Iterable[Any], *, include_sum: bool = True) -> dict[str, float | None]:
    cleaned = [float(value) for value in values if value is not None]
    if not cleaned:
        result = {"avg": None, "min": None, "max": None}
        if include_sum:
            result["sum"] = None
        return result
    result = {
        "avg": _round(sum(cleaned) / len(cleaned)),
        "min": _round(min(cleaned)),
        "max": _round(max(cleaned)),
    }
    if include_sum:
        result["sum"] = _round(sum(cleaned))
    return result


def _stage_stats(timings: list[dict[str, Any]]) -> dict[str, dict[str, float | int]]:
    """Average/min/max of each stage across successful tasks (existing values)."""
    samples: dict[str, list[float]] = {}
    for timing in timings:
        for name, stage in (timing.get("stages") or {}).items():
            value = stage.get("total_ms")
            if value is not None:
                samples.setdefault(name, []).append(float(value))
    order = [name for name in STAGE_ORDER if name in samples]
    order += sorted(set(samples).difference(STAGE_ORDER))
    return {
        name: {
            "samples": len(samples[name]),
            "avg_ms": _round(sum(samples[name]) / len(samples[name])),
            "min_ms": _round(min(samples[name])),
            "max_ms": _round(max(samples[name])),
        }
        for name in order
    }


def aggregate(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Status counts for every record, performance statistics for successes only."""
    counts = {"total": len(records), "running": 0, "succeeded": 0, "failed": 0, "other": 0}
    for record in records:
        status = record.get("status")
        counts[status if status in counts else "other"] += 1

    successful = [r for r in records if r.get("status") == "succeeded" and _metrics_available(r)]
    timing = [r.get("timing") or {} for r in successful]
    llm = [item.get("llm") or {} for item in timing]
    excluded = sum(1 for r in records if r.get("status") == "succeeded" and not _metrics_available(r))

    return {
        "status_counts": counts,
        "performance": {
            "sample_size": len(successful),
            "excluded_succeeded_without_timing": excluded,
            "total_ms": _stats(item.get("total_ms") for item in timing),
            "duration_ms": _stats(r.get("duration_ms") for r in successful),
            "decision_ms": _stats(item.get("decision_ms") for item in timing),
            "llm_ms": _stats(item.get("llm_ms", (item.get("llm") or {}).get("total_ms")) for item in timing),
            "non_llm_ms": _stats(item.get("non_llm_ms") for item in timing),
            "llm_share_pct": _stats(
                (item.get("llm_share_pct") for item in timing), include_sum=False
            ),
            "llm_calls": {
                "sum": sum(int(item.get("calls") or 0) for item in llm),
                "avg": _round(sum(int(item.get("calls") or 0) for item in llm) / len(llm)) if llm else None,
            },
            "llm_failed_calls": sum(int(item.get("failed") or 0) for item in llm),
            "stages": _stage_stats(timing),
        },
    }


def _aligned_stages(summary: dict[str, Any], stage_names: list[str]) -> tuple[dict[str, Any], list[str]]:
    stages = summary.get("stages") or {}
    aligned: dict[str, Any] = {}
    missing: list[str] = []
    for name in stage_names:
        if name in stages:
            aligned[name] = {
                "calls": stages[name]["calls"],
                "total_ms": stages[name]["total_ms"],
                "share_of_decision_pct": stages[name]["share_of_decision_pct"],
            }
        else:
            # Explicit null: "--" must not be mistaken for a zero-duration stage.
            aligned[name] = None
            missing.append(name)
    return aligned, missing


def compare_tasks(records: list[dict[str, Any] | None], requested: list[str]) -> dict[str, Any]:
    """Compare several tasks, aligning stage names and reporting gaps explicitly."""
    found = [record for record in records if record is not None]
    missing_tasks = [
        task_id for task_id, record in zip(requested, records) if record is None
    ]

    present: set[str] = set()
    for record in found:
        present.update(((record.get("timing") or {}).get("stages") or {}).keys())
    extra = sorted(present.difference(STAGE_ORDER))
    stage_names = [name for name in STAGE_ORDER if name in present] + extra

    tasks = []
    for task_id, record in zip(requested, records):
        if record is None:
            continue
        summary = summarise_task(record)
        aligned, task_missing = _aligned_stages(summary, stage_names)
        tasks.append(
            {
                "task_id": task_id,
                "status": summary["status"],
                "user_id": summary["user_id"],
                "strategy": summary["strategy"],
                "model_name": summary["model_name"],
                "created_at": summary["created_at"],
                "metrics_available": summary["metrics_available"],
                "total_ms": summary["total_ms"],
                "duration_ms": summary["duration_ms"],
                "decision_ms": summary["decision_ms"],
                "llm": summary["llm"],
                "non_llm_ms": summary["non_llm_ms"],
                "llm_calls": (summary["llm"] or {}).get("calls"),
                "llm_succeeded": (summary["llm"] or {}).get("succeeded"),
                "llm_failed": (summary["llm"] or {}).get("failed"),
                "stages": aligned,
                "missing_stages": task_missing,
                "error_message": (summary.get("error") or {}).get("message"),
            }
        )

    return {
        "requested": requested,
        "missing": missing_tasks,
        "stage_names": stage_names,
        "missing_stage_value": None,
        "tasks": tasks,
    }

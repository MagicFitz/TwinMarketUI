"""Runtime instrumentation for the single-agent probe.

Two temporary monkey patches are installed around one probe run and restored
afterwards; the formal simulation never imports this module and its source is
not modified.

* :class:`StageTimer` wraps the top-level steps of
  ``PersonalizedStockTrader.input_info`` and accumulates wall-clock time per
  stage.  Nested measured calls are attributed to the outermost stage, so no
  time is counted twice.
* :class:`LlmCallTimer` wraps ``BaseAgent.get_response`` to record every
  logical model request.  ``get_response`` swallows exceptions and returns
  ``{"error": ...}``, so both paths are treated as failures.
"""
from __future__ import annotations

import sys
import time
from datetime import datetime
from typing import Any, Callable


# Method on PersonalizedStockTrader -> stage name.  These are exactly the
# top-level calls made by input_info; none of them calls another one of them.
METHOD_STAGE: dict[str, str] = {
    "_read_news": "perception",
    "_get_rec_stock": "perception",
    "_get_environment_info": "context_retrieval",
    "_update_belief": "belief_update",
    "_choose_stocks": "stock_selection",
    "_data_collection": "data_collection",
    "_make_final_decision": "final_decision",
    "_process_decision_result": "decision_processing",
    "_intention_agent": "post_interaction",
}

# Coarse stages reported to the user, built from the fine-grained ones.
STAGE_GROUPS: dict[str, tuple[str, ...]] = {
    "perception": ("perception",),
    "analysis_and_decision": (
        "context_retrieval",
        "belief_update",
        "stock_selection",
        "data_collection",
        "final_decision",
    ),
    "decision_processing": ("decision_processing",),
    "post_interaction": ("post_interaction",),
}


class StageTimer:
    """Measure the top-level steps of the decision flow."""

    def __init__(self, target_cls: type, method_stage: dict[str, str] | None = None):
        self.target_cls = target_cls
        self.method_stage = method_stage or METHOD_STAGE
        self.samples: dict[str, list[float]] = {stage: [] for stage in set(self.method_stage.values())}
        self._depth = 0
        self._originals: dict[str, Callable[..., Any]] = {}

    def install(self) -> "StageTimer":
        for name, stage in self.method_stage.items():
            original = getattr(self.target_cls, name)

            def wrapper(*args, _original=original, _stage=stage, **kwargs):
                # A measured method calling another measured method: keep the
                # outer stage responsible so durations are not double counted.
                if self._depth:
                    return _original(*args, **kwargs)
                self._depth += 1
                started = time.perf_counter()
                try:
                    return _original(*args, **kwargs)
                finally:
                    self._depth -= 1
                    self.samples[_stage].append(time.perf_counter() - started)

            setattr(self.target_cls, name, wrapper)
            self._originals[name] = original
        return self

    def uninstall(self) -> None:
        for name, original in self._originals.items():
            setattr(self.target_cls, name, original)
        self._originals.clear()

    def summary(self) -> dict[str, dict[str, float | int]]:
        return {
            stage: {
                "calls": len(values),
                "total_ms": round(sum(values) * 1000, 2),
            }
            for stage, values in self.samples.items()
        }

    def group_summary(self) -> dict[str, dict[str, float | int]]:
        stages = self.summary()
        return {
            group: {
                "total_ms": round(sum(stages[name]["total_ms"] for name in names if name in stages), 2),
                "calls": sum(stages[name]["calls"] for name in names if name in stages),
            }
            for group, names in STAGE_GROUPS.items()
        }


class LlmCallTimer:
    """Record each logical LLM request made through BaseAgent.get_response."""

    def __init__(self, agent_cls: type):
        self.agent_cls = agent_cls
        self.calls: list[dict[str, Any]] = []
        self._original: Callable[..., Any] | None = None

    def install(self) -> "LlmCallTimer":
        self._original = self.agent_cls.get_response
        original = self._original
        calls = self.calls

        def wrapper(agent, *args, **kwargs):
            caller = sys._getframe(1).f_code.co_name
            started_at = datetime.now()
            started = time.perf_counter()
            status = "ok"
            error: str | None = None
            total_tokens: Any = None
            try:
                result = original(agent, *args, **kwargs)
                if isinstance(result, dict):
                    total_tokens = result.get("total_tokens")
                    if result.get("error"):
                        status = "failed"
                        error = str(result["error"])
                return result
            except Exception as exc:  # recorded, then re-raised unchanged
                status = "failed"
                error = f"{type(exc).__name__}: {exc}"
                raise
            finally:
                calls.append(
                    {
                        "index": len(calls) + 1,
                        "caller": caller,
                        "model": getattr(agent, "model_name", None),
                        "started_at": started_at.isoformat(timespec="milliseconds"),
                        "finished_at": datetime.now().isoformat(timespec="milliseconds"),
                        "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                        "status": status,
                        "error": error,
                        "total_tokens": total_tokens,
                    }
                )

        self.agent_cls.get_response = wrapper
        return self

    def uninstall(self) -> None:
        if self._original is not None:
            self.agent_cls.get_response = self._original
            self._original = None

    def summary(self) -> dict[str, Any]:
        total_ms = round(sum(call["duration_ms"] for call in self.calls), 2)
        failed = sum(1 for call in self.calls if call["status"] == "failed")
        return {
            "calls": len(self.calls),
            "succeeded": len(self.calls) - failed,
            "failed": failed,
            "total_ms": total_ms,
            "calls_detail": list(self.calls),
        }

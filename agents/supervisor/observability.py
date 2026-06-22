from __future__ import annotations

import contextvars
import os
import time
import uuid
from collections import defaultdict, deque
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Iterable

from loguru import logger

_CURRENT_TRACE_ID: contextvars.ContextVar[str] = contextvars.ContextVar(
    "supervisor_trace_id",
    default="",
)


def new_trace_id() -> str:
    return f"tr_{uuid.uuid4().hex}"


def get_current_trace_id() -> str:
    return _CURRENT_TRACE_ID.get() or ""


def set_current_trace_id(trace_id: str | None = None) -> contextvars.Token:
    return _CURRENT_TRACE_ID.set((trace_id or new_trace_id()).strip())


def reset_current_trace_id(token: contextvars.Token) -> None:
    _CURRENT_TRACE_ID.reset(token)


def trace_id_from_headers(headers: Any) -> str:
    for name in ("x-trace-id", "x-request-id", "traceparent"):
        value = str(headers.get(name) or "").strip()
        if not value:
            continue
        if name == "traceparent":
            parts = value.split("-")
            if len(parts) >= 3 and parts[1]:
                return f"tr_{parts[1]}"
        return value
    return new_trace_id()


def _label_key(labels: dict[str, Any] | None) -> tuple[tuple[str, str], ...]:
    return tuple(sorted((str(k), str(v)) for k, v in (labels or {}).items()))


def _percentile(values: Iterable[float], percentile: float) -> float:
    data = sorted(float(v) for v in values)
    if not data:
        return 0.0
    index = min(len(data) - 1, max(0, int(round((percentile / 100.0) * (len(data) - 1)))))
    return data[index]


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class MetricPoint:
    name: str
    labels: dict[str, str]
    value: float


class ObservabilityRegistry:
    """进程内轻量指标注册表。

    生产环境应接入 Prometheus/OpenTelemetry。当前实现先保证本地和 CI 能稳定
    看到成功率、耗时、token/cost、检索命中和工具失败率。
    """

    def __init__(self, *, max_samples: int = 2000) -> None:
        self.booted_at = time.time()
        self._max_samples = max_samples
        self._counters: dict[tuple[str, tuple[tuple[str, str], ...]], float] = defaultdict(float)
        self._histograms: dict[tuple[str, tuple[tuple[str, str], ...]], deque[float]] = defaultdict(
            lambda: deque(maxlen=max_samples)
        )
        self._recent_events: deque[dict[str, Any]] = deque(maxlen=200)

    def inc(self, name: str, value: float = 1.0, **labels: Any) -> None:
        self._counters[(name, _label_key(labels))] += value

    def observe(self, name: str, value: float, **labels: Any) -> None:
        self._histograms[(name, _label_key(labels))].append(float(value))

    def event(self, name: str, **fields: Any) -> None:
        self._recent_events.append(
            {
                "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "trace_id": get_current_trace_id(),
                "event": name,
                **fields,
            }
        )

    def record_http_request(
        self,
        *,
        method: str,
        path: str,
        status_code: int,
        duration_ms: float,
        service: str,
    ) -> None:
        status_class = f"{status_code // 100}xx"
        labels = {
            "service": service,
            "method": method.upper(),
            "path": path,
            "status_class": status_class,
        }
        self.inc("http_requests_total", status_code=status_code, **labels)
        self.observe("http_request_duration_ms", duration_ms, **labels)
        self.event(
            "http.request",
            service=service,
            method=method.upper(),
            path=path,
            status_code=status_code,
            duration_ms=round(duration_ms, 2),
        )

    def record_adapter_call(
        self,
        *,
        capability_type: str,
        capability_name: str,
        state: str,
        duration_ms: float,
        artifact_count: int = 0,
        citation_count: int = 0,
    ) -> None:
        labels = {
            "capability_type": capability_type or "unknown",
            "capability_name": capability_name or capability_type or "unknown",
            "state": state or "unknown",
        }
        self.inc("adapter_calls_total", **labels)
        self.observe("adapter_call_duration_ms", duration_ms, **labels)
        if state not in {"completed", "succeeded", "success", "ok"}:
            self.inc("adapter_failures_total", **labels)
        if citation_count:
            self.inc("retrieval_hits_total", citation_count, capability_type=labels["capability_type"])
        if artifact_count:
            self.inc("artifacts_created_total", artifact_count, capability_type=labels["capability_type"])
        self.event(
            "adapter.call",
            capability_type=labels["capability_type"],
            capability_name=labels["capability_name"],
            state=labels["state"],
            duration_ms=round(duration_ms, 2),
            artifact_count=artifact_count,
            citation_count=citation_count,
        )

    def record_llm_usage(
        self,
        *,
        provider: str,
        model: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cost_usd: float = 0.0,
    ) -> None:
        labels = {"provider": provider or "unknown", "model": model or "unknown"}
        if input_tokens:
            self.inc("llm_input_tokens_total", input_tokens, **labels)
        if output_tokens:
            self.inc("llm_output_tokens_total", output_tokens, **labels)
        if cost_usd:
            self.inc("llm_cost_usd_total", cost_usd, **labels)

    def _counter_points(self) -> list[MetricPoint]:
        points: list[MetricPoint] = []
        for (name, labels), value in sorted(self._counters.items()):
            points.append(MetricPoint(name=name, labels=dict(labels), value=value))
        return points

    def _histogram_points(self) -> dict[str, list[dict[str, Any]]]:
        out: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for (name, labels), values in sorted(self._histograms.items()):
            sample = list(values)
            out[name].append(
                {
                    "labels": dict(labels),
                    "count": len(sample),
                    "avg": round(sum(sample) / len(sample), 2) if sample else 0.0,
                    "p50": round(_percentile(sample, 50), 2),
                    "p95": round(_percentile(sample, 95), 2),
                    "max": round(max(sample), 2) if sample else 0.0,
                }
            )
        return dict(out)

    def snapshot(self) -> dict[str, Any]:
        return {
            "trace_id": get_current_trace_id(),
            "uptime_seconds": round(time.time() - self.booted_at, 2),
            "counters": [{"name": p.name, "labels": p.labels, "value": p.value} for p in self._counter_points()],
            "histograms": self._histogram_points(),
            "recent_events": list(self._recent_events)[-50:],
        }

    def dashboard(self) -> dict[str, Any]:
        http_total = 0.0
        http_errors = 0.0
        adapter_total = 0.0
        adapter_failures = 0.0
        tool_failures = 0.0
        retrieval_hits = 0.0
        input_tokens = 0.0
        output_tokens = 0.0
        cost_usd = 0.0
        for (name, labels), value in self._counters.items():
            label_map = dict(labels)
            if name == "http_requests_total":
                http_total += value
                if label_map.get("status_class") in {"4xx", "5xx"}:
                    http_errors += value
            elif name == "adapter_calls_total":
                adapter_total += value
            elif name == "adapter_failures_total":
                adapter_failures += value
                tool_failures += value
            elif name == "retrieval_hits_total":
                retrieval_hits += value
            elif name == "llm_input_tokens_total":
                input_tokens += value
            elif name == "llm_output_tokens_total":
                output_tokens += value
            elif name == "llm_cost_usd_total":
                cost_usd += value

        http_latencies = [
            value
            for (name, _labels), values in self._histograms.items()
            if name == "http_request_duration_ms"
            for value in values
        ]
        adapter_latencies = [
            value
            for (name, _labels), values in self._histograms.items()
            if name == "adapter_call_duration_ms"
            for value in values
        ]
        success_rate = 1.0 if http_total <= 0 else max(0.0, 1.0 - (http_errors / http_total))
        adapter_failure_rate = 0.0 if adapter_total <= 0 else adapter_failures / adapter_total
        p95_http_ms = _percentile(http_latencies, 95)
        p95_adapter_ms = _percentile(adapter_latencies, 95)

        alerts = []
        error_threshold = _env_float("SUPERVISOR_ALERT_ERROR_RATE_THRESHOLD", 0.1)
        latency_threshold = _env_float("SUPERVISOR_ALERT_P95_MS_THRESHOLD", 5000.0)
        tool_failure_threshold = _env_float("SUPERVISOR_ALERT_TOOL_FAILURE_RATE_THRESHOLD", 0.2)
        if http_total and (http_errors / http_total) >= error_threshold:
            alerts.append(
                {
                    "severity": "warning",
                    "code": "http_error_rate_high",
                    "message": f"HTTP error rate {http_errors / http_total:.2%} >= {error_threshold:.2%}",
                }
            )
        if p95_http_ms >= latency_threshold:
            alerts.append(
                {
                    "severity": "warning",
                    "code": "http_p95_latency_high",
                    "message": f"HTTP p95 {p95_http_ms:.0f}ms >= {latency_threshold:.0f}ms",
                }
            )
        if adapter_total and adapter_failure_rate >= tool_failure_threshold:
            alerts.append(
                {
                    "severity": "warning",
                    "code": "tool_failure_rate_high",
                    "message": f"Adapter failure rate {adapter_failure_rate:.2%} >= {tool_failure_threshold:.2%}",
                }
            )

        return {
            "trace_id": get_current_trace_id(),
            "uptime_seconds": round(time.time() - self.booted_at, 2),
            "health": "degraded" if alerts else "ok",
            "sli": {
                "success_rate": round(success_rate, 4),
                "http_request_count": int(http_total),
                "http_error_count": int(http_errors),
                "http_p95_ms": round(p95_http_ms, 2),
                "adapter_call_count": int(adapter_total),
                "adapter_failure_rate": round(adapter_failure_rate, 4),
                "adapter_p95_ms": round(p95_adapter_ms, 2),
                "retrieval_hits": int(retrieval_hits),
                "tool_failures": int(tool_failures),
                "llm_input_tokens": int(input_tokens),
                "llm_output_tokens": int(output_tokens),
                "llm_cost_usd": round(cost_usd, 6),
            },
            "alerts": alerts,
        }

    def prometheus_text(self) -> str:
        lines = []
        for point in self._counter_points():
            label_text = ",".join(f'{k}="{v}"' for k, v in point.labels.items())
            suffix = f"{{{label_text}}}" if label_text else ""
            lines.append(f"{point.name}{suffix} {point.value}")
        for name, items in self._histogram_points().items():
            for item in items:
                labels = item["labels"]
                label_text = ",".join(f'{k}="{v}"' for k, v in labels.items())
                suffix = f"{{{label_text}}}" if label_text else ""
                lines.append(f"{name}_count{suffix} {item['count']}")
                lines.append(f"{name}_avg{suffix} {item['avg']}")
                lines.append(f"{name}_p95{suffix} {item['p95']}")
        return "\n".join(lines) + "\n"


_GLOBAL_REGISTRY = ObservabilityRegistry()


def get_observability() -> ObservabilityRegistry:
    return _GLOBAL_REGISTRY


def _count_result_items(result: dict[str, Any], key: str) -> int:
    metadata = result.get("metadata") if isinstance(result, dict) else {}
    items = metadata.get(key) if isinstance(metadata, dict) else None
    return len(items) if isinstance(items, list) else 0


def record_adapter_result(
    *,
    capability_type: str,
    capability_name: str,
    result: dict[str, Any],
    duration_ms: float,
) -> None:
    get_observability().record_adapter_call(
        capability_type=capability_type,
        capability_name=capability_name,
        state=str(result.get("state") or "unknown"),
        duration_ms=duration_ms,
        artifact_count=_count_result_items(result, "artifacts"),
        citation_count=_count_result_items(result, "citations"),
    )


@contextmanager
def observed_trace(trace_id: str | None = None):
    token = set_current_trace_id(trace_id)
    try:
        yield get_current_trace_id()
    finally:
        reset_current_trace_id(token)


def install_observability(app: Any, *, service_name: str) -> None:
    if getattr(app.state, "supervisor_observability_installed", False):
        return
    app.state.supervisor_observability_installed = True

    @app.middleware("http")
    async def _observability_middleware(request, call_next):  # type: ignore[no-untyped-def]
        trace_id = trace_id_from_headers(request.headers)
        token = set_current_trace_id(trace_id)
        start = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = int(getattr(response, "status_code", 200))
            response.headers["X-Trace-Id"] = trace_id
            return response
        except Exception:
            logger.bind(name=__name__, trace_id=trace_id).exception(
                "event=http.request_failed service={} method={} path={}",
                service_name,
                request.method,
                request.url.path,
            )
            raise
        finally:
            duration_ms = (time.perf_counter() - start) * 1000
            get_observability().record_http_request(
                method=request.method,
                path=request.url.path,
                status_code=status_code,
                duration_ms=duration_ms,
                service=service_name,
            )
            logger.bind(name=__name__, trace_id=trace_id).info(
                "event=http.request service={} method={} path={} status_code={} latency_ms={:.2f}",
                service_name,
                request.method,
                request.url.path,
                status_code,
                duration_ms,
            )
            reset_current_trace_id(token)

    @app.get("/observability/metrics")
    async def _observability_metrics():  # type: ignore[no-untyped-def]
        return get_observability().snapshot()

    @app.get("/observability/dashboard")
    async def _observability_dashboard():  # type: ignore[no-untyped-def]
        return get_observability().dashboard()

    @app.get("/observability/metrics/prometheus")
    async def _observability_prometheus():  # type: ignore[no-untyped-def]
        from fastapi.responses import PlainTextResponse

        return PlainTextResponse(get_observability().prometheus_text())

"""OpenTelemetry tracing and Prometheus metrics (OPS-02, PERF-01, PERF-03)."""

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from prometheus_client import Counter, Gauge, Histogram

# Prometheus metrics
COMMAND_LATENCY_SECONDS = Histogram(
    "aux_command_latency_seconds",
    "Command processing latency from receipt to broadcast (PERF-01)",
    labelnames=["command_type"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5),
)

SYNC_SPREAD_MS = Histogram(
    "aux_sync_spread_ms",
    "Reported playback sync spread across participants in ms (PERF-03)",
    buckets=(10, 25, 50, 100, 150, 250, 300, 500, 1000, 2500),
)

ROOM_ACTOR_QUEUE_DEPTH = Gauge(
    "aux_room_actor_queue_depth",
    "Current inbox queue depth per room actor",
    labelnames=["room_id"],
)

LEASE_CHURN_TOTAL = Counter(
    "aux_lease_churn_total",
    "Room ownership lease acquisitions, renewals, and losses",
    labelnames=["event"],
)

ACTIVE_ROOMS = Gauge(
    "aux_active_rooms",
    "Number of active room actors hosted on this instance",
)

ACTIVE_SOCKETS = Gauge(
    "aux_active_sockets",
    "Number of active WebSocket connections on this instance",
)

COMMAND_ERRORS_TOTAL = Counter(
    "aux_command_errors_total",
    "Command errors by error code",
    labelnames=["code"],
)


def configure_telemetry(service_name: str = "aux-backend") -> trace.Tracer:
    resource = Resource.create({"service.name": service_name})
    provider = TracerProvider(resource=resource)
    trace.set_tracer_provider(provider)
    return trace.get_tracer(service_name)


def get_tracer() -> trace.Tracer:
    return trace.get_tracer("aux-backend")

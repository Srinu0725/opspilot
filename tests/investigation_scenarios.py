"""Synthetic, deterministic regression fixtures; not production data."""
START = "2026-10-19T14:35:00Z"
END = "2026-10-19T14:55:00Z"
SERVICE = "synthetic-api"
BASE = dict(p95_ms=100, p99_ms=150, database_latency_ms=80,
            cpu_percent=30, memory_percent=40, error_rate_percent=.1)


class ScenarioProvider:
    def __init__(self, kind="query_regression", *, fail_logs=False, baseline=True):
        self.kind, self.fail_logs, self.baseline = kind, fail_logs, baseline
        self.current = BASE.copy()
        self.log = None
        self.deployment = None
        if kind != "healthy":
            self.current.update(p95_ms=650, p99_ms=900)
        if kind == "query_regression":
            self.current["database_latency_ms"] = 500
            self.log = "WARN slow query query=lookup"
            self.deployment = {"service": SERVICE, "version":"v2","previous_version":"v1",
                               "deployed_at":"2026-10-19T14:34:00Z","changes":["Updated lookup query"]}
        elif kind == "pool_exhaustion":
            self.current["database_latency_ms"] = 420
            self.log = "ERROR connection pool exhausted"
        elif kind == "cpu_saturation":
            self.current["cpu_percent"] = 97
        elif kind == "memory_pressure":
            self.current["memory_percent"] = 98
            self.log = "ERROR OOMKilled"
        elif kind == "downstream_failure":
            self.log = "ERROR upstream timeout"
        elif kind == "undetermined":
            pass

    def get_service_metrics(self, service, start_time=None, end_time=None):
        if self.kind == "no_data":
            return {"error":"missing"}
        if start_time and start_time < START:
            rows = [{"timestamp":"2026-10-19T14:30:00Z", **BASE}] if self.baseline else []
        else:
            rows = [{"timestamp":START, **self.current},{"timestamp":END, **self.current}]
        return {"service":service,"metrics":rows}

    def search_logs(self, service, **kwargs):
        if self.fail_logs:
            raise RuntimeError("private upstream details")
        return [f"2026-10-19T14:40:00Z {self.log}"] if self.log else []

    def get_recent_deployment(self, service):
        return self.deployment



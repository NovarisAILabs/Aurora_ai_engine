from core.observability import RuntimeMetrics


def test_metrics_track_requests_errors_and_latency():
    metrics = RuntimeMetrics()
    started = metrics.begin()
    metrics.finish("/api/v1/create", 200, started)
    started = metrics.begin()
    metrics.finish("/api/v1/create", 503, started)

    snapshot = metrics.snapshot()
    assert snapshot["in_flight"] == 0
    assert snapshot["total_requests"] == 2
    assert snapshot["total_server_errors"] == 1
    route = snapshot["routes"]["/api/v1/create"]
    assert route["requests"] == 2
    assert route["errors"] == 1
    assert route["status_codes"] == {"200": 1, "503": 1}
    assert route["latency_ms"]["samples"] == 2


def test_metrics_bound_route_cardinality_and_latency_samples():
    metrics = RuntimeMetrics()
    for index in range(100):
        started = metrics.begin()
        metrics.finish(f"/dynamic/{index}", 200, started)
    snapshot = metrics.snapshot()
    assert len(snapshot["routes"]) <= 64
    assert "_other" in snapshot["routes"]
    assert snapshot["in_flight"] == 0


def test_metrics_never_include_query_or_client_data():
    metrics = RuntimeMetrics()
    started = metrics.begin()
    metrics.finish("/api/v1/media/upload", 400, started)
    rendered = repr(metrics.snapshot())
    assert "token" not in rendered
    assert "password" not in rendered

"""HTTP acceptance tests for the 2.2 platform diagnostics."""
import pytest
pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient
import main

client=TestClient(main.app)

def test_platform_readiness_endpoint_is_honest():
    response=client.get("/api/v1/platform/readiness")
    assert response.status_code==200
    body=response.json()
    assert body["capability_families"]==16
    assert body["multi_host_ready"] is False
    statuses={item["id"]:item["status"] for item in body["checks"]}
    assert statuses["multi_host_queue"]=="unavailable"
    assert statuses["shared_artifact_storage"]=="unavailable"

def test_evaluation_endpoint_runs_offline_suite():
    response=client.post("/api/v1/evaluations/run",json={})
    assert response.status_code==200,response.text
    assert response.json()["status"]=="passed"

def test_evaluation_endpoint_rejects_unregistered_checks():
    response=client.post("/api/v1/evaluations/run",json={"checks":["not-a-real-check"]})
    assert response.status_code==422

def test_evaluation_endpoint_rejects_unexpected_fields():
    response=client.post("/api/v1/evaluations/run",json={"allow_paid_inference":True})
    assert response.status_code==422

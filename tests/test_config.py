"""Unit tests for configuration defaults and environment overrides (task 1.3)."""

from __future__ import annotations

import json

import pytest

from sis.config import Settings


def test_settings_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "SIS_MONGO_URI",
        "SIS_MONGO_DB",
        "SIS_EMBEDDER",
        "SIS_SIMILARITY_THRESHOLD",
        "SIS_ASSESSMENT_TTL_SECONDS",
        "SIS_PROJECTION_TTL_SECONDS",
        "SIS_SEVERITY_WEIGHTS",
        "SIS_CI_CLASS_LEVEL_MAP",
        "SIS_API_KEY",
        "SIS_NETBOX_WEBHOOK_SECRET",
        "SIS_SERVICENOW_WEBHOOK_SECRET",
    ):
        monkeypatch.delenv(key, raising=False)

    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.api_key == ""
    assert settings.netbox_webhook_secret == ""
    assert settings.servicenow_webhook_secret == ""
    assert settings.mongo_uri == "mongodb://localhost:27017/?directConnection=true"
    assert settings.mongo_db == "service_impact_store"
    assert settings.embedder == "voyage"
    assert settings.embedding_model == "voyage-3.5"
    assert settings.embedding_dims == 1024
    assert settings.severity_weights == {
        "critical": 0,
        "major": 40,
        "minor": 75,
        "warning": 90,
        "none": 100,
    }
    assert settings.similarity_threshold == 0.75
    assert settings.assessment_ttl_seconds == 86400
    assert settings.projection_ttl_seconds == 86400
    assert settings.map_source_type("dcim.device") == ("resource", "device")
    assert settings.map_source_type("cmdb_ci_service_business") == (
        "customer_service",
        "customer_service",
    )
    assert settings.map_source_type("unknown.thing") == ("resource", "unknown.thing")


def test_settings_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SIS_API_KEY", "override-api-key")
    monkeypatch.setenv("SIS_NETBOX_WEBHOOK_SECRET", "override-netbox-secret")
    monkeypatch.setenv("SIS_SERVICENOW_WEBHOOK_SECRET", "override-servicenow-secret")
    monkeypatch.setenv("SIS_MONGO_URI", "mongodb://mongo:27017/?replicaSet=rs0")
    monkeypatch.setenv("SIS_MONGO_DB", "sis_test")
    monkeypatch.setenv("SIS_NETBOX_URL", "http://netbox.example:8080")
    monkeypatch.setenv("SIS_NETBOX_TOKEN", "nb-read-token")
    monkeypatch.setenv("SIS_SERVICENOW_URL", "http://snow.example:8080")
    monkeypatch.setenv("SIS_SERVICENOW_TOKEN", "sn-read-token")
    monkeypatch.setenv("SIS_EMBEDDER", "hash")
    monkeypatch.setenv("SIS_SIMILARITY_THRESHOLD", "0.82")
    monkeypatch.setenv("SIS_ASSESSMENT_TTL_SECONDS", "1800")
    monkeypatch.setenv("SIS_PROJECTION_TTL_SECONDS", "3600")
    monkeypatch.setenv(
        "SIS_SEVERITY_WEIGHTS",
        json.dumps({"critical": 0, "major": 50, "minor": 80, "warning": 95, "none": 100}),
    )
    monkeypatch.setenv(
        "SIS_CI_CLASS_LEVEL_MAP",
        json.dumps({"custom.vpn": ["customer_service", "l3vpn"]}),
    )

    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.api_key == "override-api-key"
    assert settings.netbox_webhook_secret == "override-netbox-secret"
    assert settings.servicenow_webhook_secret == "override-servicenow-secret"
    assert settings.mongo_uri == "mongodb://mongo:27017/?replicaSet=rs0"
    assert settings.mongo_db == "sis_test"
    assert settings.netbox_url == "http://netbox.example:8080"
    assert settings.netbox_token == "nb-read-token"
    assert settings.servicenow_url == "http://snow.example:8080"
    assert settings.servicenow_token == "sn-read-token"
    assert settings.embedder == "hash"
    assert settings.similarity_threshold == 0.82
    assert settings.assessment_ttl_seconds == 1800
    assert settings.projection_ttl_seconds == 3600
    assert settings.severity_weights["major"] == 50
    assert settings.map_source_type("custom.vpn") == ("customer_service", "l3vpn")

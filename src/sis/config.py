"""Environment-driven application configuration."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def default_severity_weights() -> dict[str, int]:
    """Default severity-to-health score mapping (design D8)."""
    return {
        "critical": 0,
        "major": 40,
        "minor": 75,
        "warning": 90,
        "none": 100,
    }


def default_ci_class_level_map() -> dict[str, tuple[str, str]]:
    """Default mapping from source object types / ServiceNow CI classes to (level, kind)."""
    return {
        # NetBox object types
        "dcim.site": ("resource", "site"),
        "dcim.device": ("resource", "device"),
        "dcim.interface": ("resource", "interface"),
        "dcim.cable": ("resource", "cable"),
        "circuits.circuit": ("resource", "circuit"),
        "ipam.ipaddress": ("resource", "ip_address"),
        "ipam.service": ("network_service", "service"),
        "service.type": ("network_service", "service_type"),
        "service.instance": ("network_service", "service_instance"),
        "customer.service": ("customer_service", "customer_service"),
        "customer.topology": ("customer_topology", "customer_topology"),
        # ServiceNow CI classes
        "cmdb_ci_ip_router": ("resource", "device"),
        "cmdb_ci_ip_switch": ("resource", "device"),
        "cmdb_ci_netgear": ("resource", "device"),
        "cmdb_ci_circuit": ("resource", "circuit"),
        "cmdb_ci_service_technical": ("network_service", "network_service"),
        "cmdb_ci_service_business": ("customer_service", "customer_service"),
        "cmdb_ci_service_discovered": ("customer_service", "customer_service"),
        "cmdb_ci_customer_topology": ("customer_topology", "customer_topology"),
    }


class Settings(BaseSettings):
    """Service Impact Store configuration loaded from SIS_* environment variables."""

    model_config = SettingsConfigDict(
        env_prefix="SIS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # MongoDB
    mongo_uri: str = "mongodb://localhost:27017/?directConnection=true"
    mongo_db: str = "service_impact_store"

    # API auth — required by the FastAPI process; empty means unset (no built-in default)
    api_key: str = ""

    # Reference external sources (read-only)
    netbox_url: str = "http://localhost:8001"
    netbox_token: str = ""
    # HMAC webhook secrets — required by the FastAPI process; empty means unset
    netbox_webhook_secret: str = ""
    servicenow_url: str = "http://localhost:8002"
    servicenow_token: str = ""
    servicenow_webhook_secret: str = ""

    # Embeddings (design D10)
    embedder: Literal["voyage", "local", "hash"] = "voyage"
    embedding_model: str = "voyage-3.5"
    embedding_dims: int = 1024
    voyage_api_key: str = ""
    local_embedder_model: str = "BAAI/bge-large-en-v1.5"

    # Health scoring (design D8)
    severity_weights: dict[str, int] = Field(default_factory=default_severity_weights)

    # RAG estimation thresholds (design D11)
    similarity_threshold: float = 0.75
    min_similar_neighbours: int = 3
    high_confidence_neighbours: int = 5
    high_confidence_similarity: float = 0.85
    high_confidence_iqr_ratio: float = 0.5
    vector_num_candidates: int = 150
    vector_limit: int = 10

    # TTL & operational windows
    assessment_ttl_seconds: int = 86400
    projection_ttl_seconds: int = 86400
    entity_history_retention_days: int = 30
    webhook_debounce_seconds: float = 2.0
    correlation_window_seconds: int = 3600

    # Reconciliation & mapping
    correlation_keys: list[str] = Field(default_factory=lambda: ["serial", "hostname"])
    ci_class_level_map: dict[str, tuple[str, str]] = Field(
        default_factory=default_ci_class_level_map
    )

    def map_source_type(self, source_type: str) -> tuple[str, str]:
        """Resolve a source object type or CI class to (level, kind)."""
        if source_type in self.ci_class_level_map:
            return self.ci_class_level_map[source_type]
        return ("resource", source_type)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()

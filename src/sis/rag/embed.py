"""Embedding protocol, implementations, summary templates, and hash-gated regeneration (D10)."""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Sequence
from typing import Protocol

from sis.config import Settings
from sis.models import EntityDocument, ItsmRecordDocument, OutageEnvelopeDocument

_TOKEN_RE = re.compile(r"[a-z0-9]+")


class Embedder(Protocol):
    """Protocol implemented by Voyage, local, and deterministic hash embedders."""

    @property
    def model_id(self) -> str: ...

    @property
    def dims(self) -> int: ...

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_one(self, text: str) -> list[float]: ...


class HashEmbedder:
    """Deterministic feature-hashing embedder for tests and offline benchmarks.

    Produces unit-normalised vectors where texts sharing tokens have high cosine
    similarity, enabling realistic RAG retrieval tests without external calls.
    """

    def __init__(self, dims: int = 1024, model_id: str | None = None) -> None:
        if dims <= 0:
            raise ValueError("dims must be positive")
        self._dims = dims
        self._model_id = model_id or f"hash-{dims}"

    @property
    def model_id(self) -> str:
        return self._model_id

    @property
    def dims(self) -> int:
        return self._dims

    def embed_one(self, text: str) -> list[float]:
        vec = [0.0] * self._dims
        tokens = _TOKEN_RE.findall(text.lower())
        features: list[str] = list(tokens)
        # Add word bigrams for stronger phrase similarity
        for i in range(len(tokens) - 1):
            features.append(f"{tokens[i]}_{tokens[i + 1]}")
        if not features:
            features = [text or "__empty__"]

        for feat in features:
            digest = hashlib.sha256(feat.encode("utf-8")).digest()
            idx = int.from_bytes(digest[:4], "big") % self._dims
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign

        norm = math.sqrt(sum(v * v for v in vec))
        if norm == 0.0:
            vec[0] = 1.0
            return vec
        return [v / norm for v in vec]

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self.embed_one(t) for t in texts]


class LocalEmbedder:
    """Offline sentence-transformers embedder (optional dependency)."""

    def __init__(
        self,
        model_name: str = "BAAI/bge-large-en-v1.5",
        dims: int = 1024,
    ) -> None:
        self._model_id = model_name
        self._dims = dims
        self._model: object | None = None

    @property
    def model_id(self) -> str:
        return self._model_id

    @property
    def dims(self) -> int:
        return self._dims

    def _load(self) -> object:
        if self._model is None:
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as exc:
                raise RuntimeError(
                    "LocalEmbedder requires the 'local-embed' extra (uv sync --extra local-embed)."
                ) from exc
            self._model = SentenceTransformer(self._model_id)
        return self._model

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        model = self._load()
        raw = model.encode(list(texts), normalize_embeddings=True)  # type: ignore[attr-defined]
        results: list[list[float]] = []
        for row in raw:
            values = [float(x) for x in row]
            if len(values) < self._dims:
                values.extend([0.0] * (self._dims - len(values)))
            elif len(values) > self._dims:
                values = values[: self._dims]
            results.append(values)
        return results

    def embed_one(self, text: str) -> list[float]:
        return self.embed([text])[0]


class VoyageEmbedder:
    """MongoDB Voyage AI embedder (default production/prototype provider)."""

    def __init__(
        self,
        api_key: str,
        model_name: str = "voyage-3.5",
        dims: int = 1024,
    ) -> None:
        if not api_key:
            raise ValueError("SIS_VOYAGE_API_KEY is required when embedder='voyage'")
        self._api_key = api_key
        self._model_id = model_name
        self._dims = dims
        self._client: object | None = None

    @property
    def model_id(self) -> str:
        return self._model_id

    @property
    def dims(self) -> int:
        return self._dims

    def _load_client(self) -> object:
        if self._client is None:
            try:
                import voyageai
            except ImportError as exc:
                raise RuntimeError(
                    "VoyageEmbedder requires the 'voyage' extra (uv sync --extra voyage)."
                ) from exc
            self._client = voyageai.Client(api_key=self._api_key)
        return self._client

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        client = self._load_client()
        response = client.embed(  # type: ignore[attr-defined]
            list(texts),
            model=self._model_id,
            output_dimension=self._dims,
        )
        return [[float(x) for x in vec] for vec in response.embeddings]

    def embed_one(self, text: str) -> list[float]:
        return self.embed([text])[0]


def build_embedder(settings: Settings) -> Embedder:
    """Instantiate the configured embedder from Settings."""
    if settings.embedder == "hash":
        return HashEmbedder(dims=settings.embedding_dims)
    if settings.embedder == "local":
        return LocalEmbedder(
            model_name=settings.local_embedder_model,
            dims=settings.embedding_dims,
        )
    return VoyageEmbedder(
        api_key=settings.voyage_api_key,
        model_name=settings.embedding_model,
        dims=settings.embedding_dims,
    )


def compute_summary_hash(summary: str) -> str:
    """Return a deterministic SHA-256 hex digest of summary text."""
    return hashlib.sha256(summary.encode("utf-8")).hexdigest()


def render_entity_summary(entity: EntityDocument) -> str:
    """Deterministic textual summary for entity vector embeddings."""
    parts = [
        f"{entity.level} {entity.kind} {entity.name}",
    ]
    if entity.site:
        parts.append(f"site={entity.site}")
    if entity.customer_id:
        parts.append(f"customer={entity.customer_id}")
    if entity.service_type_id:
        parts.append(f"service_type={entity.service_type_id}")
    if entity.attrs:
        attr_pairs = [
            f"{k}={entity.attrs[k]}" for k in sorted(entity.attrs) if entity.attrs[k] is not None
        ]
        if attr_pairs:
            parts.append("attrs: " + ", ".join(attr_pairs))
    if entity.edges:
        edge_strs = sorted(f"{e.rel}({e.type})->{e.target}" for e in entity.edges)
        parts.append("edges: " + "; ".join(edge_strs))
    return " | ".join(parts)


def render_itsm_summary(record: ItsmRecordDocument) -> str:
    """Deterministic textual summary for ITSM record vector embeddings."""
    parts = [
        f"{record.record_type} {record.ticket_id} state={record.state}",
        record.short_description,
    ]
    if record.description:
        parts.append(record.description)
    if record.cause_code:
        parts.append(f"cause={record.cause_code}")
    if record.assignment_group:
        parts.append(f"group={record.assignment_group}")
    if record.resolution:
        parts.append(f"resolution={record.resolution}")
    if record.work_notes:
        parts.append("notes: " + "; ".join(record.work_notes))
    if record.ci_ids:
        parts.append("cis: " + ", ".join(sorted(record.ci_ids)))
    return " | ".join(parts)


def render_outage_summary(outage: OutageEnvelopeDocument, scope_note: str = "") -> str:
    """Deterministic textual summary for outage envelope vector embeddings."""
    parts = [
        f"{outage.kind} outage {outage.id} lifecycle={outage.lifecycle_state} "
        f"freeze={outage.freeze_state}",
    ]
    if outage.window.started_at:
        parts.append(f"started={outage.window.started_at.isoformat()}")
    if outage.window.planned_start and outage.window.planned_end:
        parts.append(
            f"planned={outage.window.planned_start.isoformat()}..{outage.window.planned_end.isoformat()}"
        )
    if outage.root_cause.engines:
        engine_causes = sorted(f"{c.source}:{c.detail}" for c in outage.root_cause.engines)
        parts.append("engine_cause: " + "; ".join(engine_causes))
    if outage.root_cause.tickets:
        ticket_causes = sorted(f"{c.source}:{c.detail}" for c in outage.root_cause.tickets)
        parts.append("ticket_cause: " + "; ".join(ticket_causes))
    if outage.ticket_links:
        tickets = sorted(f"{t.ticket_id}({t.role})" for t in outage.ticket_links)
        parts.append("tickets: " + ", ".join(tickets))
    if scope_note:
        parts.append(f"scope: {scope_note}")
    return " | ".join(parts)


def ensure_embedding(
    summary: str,
    existing_hash: str,
    existing_embedding: list[float] | None,
    existing_model: str | None,
    embedder: Embedder,
) -> tuple[str, list[float], str, bool]:
    """Return (summary_hash, vector, model_id, regenerated), skipping work when unchanged."""
    new_hash = compute_summary_hash(summary)
    if (
        existing_embedding is not None
        and existing_hash == new_hash
        and existing_model == embedder.model_id
    ):
        return new_hash, existing_embedding, existing_model, False
    vector = embedder.embed_one(summary)
    return new_hash, vector, embedder.model_id, True

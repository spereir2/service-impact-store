"""Unit tests for embedders, summary templates, and hash-gated regeneration (task 1.7)."""

from __future__ import annotations

import math
from collections.abc import Sequence

import pytest

from sis.config import Settings
from sis.models import (
    Edge,
    EntityDocument,
    ItsmRecordDocument,
    OutageEnvelopeDocument,
    RootCause,
    RootCauseEntry,
    TicketLink,
)
from sis.rag.embed import (
    HashEmbedder,
    VoyageEmbedder,
    build_embedder,
    ensure_embedding,
    render_entity_summary,
    render_itsm_summary,
    render_outage_summary,
)


class CountingEmbedder(HashEmbedder):
    def __init__(self, dims: int = 1024) -> None:
        super().__init__(dims=dims, model_id="counting-hash")
        self.calls = 0

    def embed_one(self, text: str) -> list[float]:
        self.calls += 1
        return super().embed_one(text)

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self.embed_one(t) for t in texts]


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_hash_embedder_deterministic_and_normalised() -> None:
    emb = HashEmbedder(dims=1024)
    v1 = emb.embed_one("fibre cut affecting Manchester enterprise VPN")
    v2 = emb.embed_one("fibre cut affecting Manchester enterprise VPN")
    v3 = emb.embed_one("fibre cut on Manchester core VPN circuit")
    v4 = emb.embed_one("scheduled software upgrade in Edinburgh data centre")

    assert len(v1) == 1024
    assert v1 == v2
    assert math.isclose(math.sqrt(sum(x * x for x in v1)), 1.0, rel_tol=1e-6)
    assert _cosine(v1, v3) > _cosine(v1, v4)


def test_entity_summary_deterministic_independent_of_attr_and_edge_order() -> None:
    e1 = EntityDocument(
        _id="ent:cs:1",
        level="customer_service",
        kind="l3vpn",
        name="Acme VPN",
        site="MAN1",
        customer_id="cust-acme",
        attrs={"tier": "gold", "bandwidth": "10G"},
        edges=[
            Edge(target="ent:ns:b", rel="depends_on", type="informational"),
            Edge(target="ent:ns:a", rel="depends_on", type="impacting"),
        ],
    )
    e2 = EntityDocument(
        _id="ent:cs:1",
        level="customer_service",
        kind="l3vpn",
        name="Acme VPN",
        site="MAN1",
        customer_id="cust-acme",
        attrs={"bandwidth": "10G", "tier": "gold"},
        edges=[
            Edge(target="ent:ns:a", rel="depends_on", type="impacting"),
            Edge(target="ent:ns:b", rel="depends_on", type="informational"),
        ],
    )
    assert render_entity_summary(e1) == render_entity_summary(e2)


def test_ensure_embedding_skips_when_summary_unchanged_and_records_model() -> None:
    emb = CountingEmbedder(dims=128)
    ent = EntityDocument(
        _id="ent:dev:1",
        level="resource",
        kind="device",
        name="man-core-r1",
        site="MAN1",
    )
    summary = render_entity_summary(ent)
    h1, v1, m1, regen1 = ensure_embedding(summary, "", None, None, emb)
    assert regen1 is True
    assert m1 == "counting-hash"
    assert emb.calls == 1

    # Unchanged summary skips re-embedding
    h2, v2, m2, regen2 = ensure_embedding(summary, h1, v1, m1, emb)
    assert regen2 is False
    assert h2 == h1
    assert v2 == v1
    assert m2 == m1
    assert emb.calls == 1

    # Changed summary triggers re-embedding
    ent.edges.append(Edge(target="ent:cir:1", rel="depends_on", type="impacting"))
    new_summary = render_entity_summary(ent)
    h3, v3, m3, regen3 = ensure_embedding(new_summary, h2, v2, m2, emb)
    assert regen3 is True
    assert h3 != h2
    assert m3 == "counting-hash"
    assert emb.calls == 2

    # Changed model triggers re-embedding even with same summary
    emb2 = HashEmbedder(dims=128, model_id="new-model-v2")
    _, _, m4, regen4 = ensure_embedding(new_summary, h3, v3, m3, emb2)
    assert regen4 is True
    assert m4 == "new-model-v2"


def test_itsm_and_outage_summary_rendering() -> None:
    prb = ItsmRecordDocument(
        _id="itsm:sn:PRB001",
        record_type="problem",
        ticket_id="PRB001",
        state="Resolved",
        short_description="Line card failure on core router",
        resolution="Replaced line card LC-2 and verified BGP convergence",
        fix_duration_s=5400.0,
        ci_ids=["ent:dev:1"],
    )
    s_prb = render_itsm_summary(prb)
    assert "PRB001" in s_prb
    assert "Replaced line card LC-2" in s_prb

    outage = OutageEnvelopeDocument(
        _id="out:1",
        kind="unplanned",
        lifecycle_state="active",
        ticket_links=[TicketLink(ticket_type="incident", ticket_id="INC001", role="primary")],
        root_cause=RootCause(
            engines=[RootCauseEntry(source="engine-optical", detail="fibre cut on circuit 77")]
        ),
    )
    s_out = render_outage_summary(outage, scope_note="2 customer services at MAN1")
    assert "unplanned outage out:1" in s_out
    assert "fibre cut on circuit 77" in s_out
    assert "2 customer services at MAN1" in s_out


def test_build_embedder_factory() -> None:
    s_hash = Settings(_env_file=None, embedder="hash", embedding_dims=64)  # type: ignore[call-arg]
    e_hash = build_embedder(s_hash)
    assert isinstance(e_hash, HashEmbedder)
    assert e_hash.dims == 64

    with pytest.raises(ValueError, match="SIS_VOYAGE_API_KEY"):
        VoyageEmbedder(api_key="")

# Embeddings, `$vectorSearch`, and RAG

RAG in SIS means: turn text into a vector, retrieve similar stored documents with MongoDB Atlas Vector Search, then estimate outage duration or time-to-fix from those neighbours. The pieces are `src/sis/rag/embed.py`, `retrieve.py`, and `estimate.py`.

## The Embedder protocol

Covered as typing in [02-intermediate/05-typing.md](../02-intermediate/05-typing.md). `build_embedder` chooses an implementation from `settings.embedder`:

```178:191:src/sis/rag/embed.py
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
```

Compose and tests use `hash` so no external model is required. `HashEmbedder` tokenises text, hashes tokens and bigrams into buckets, and L2-normalises the vector so cosine similarity is meaningful.

## Summaries and hash-gated regeneration

Entities, ITSM records, and outages each have a deterministic summary renderer. `ensure_embedding` skips the model when the summary hash and model id are unchanged:

```275:285:src/sis/rag/embed.py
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
```

The ingestion runner calls this when an entity is new or materially changed.

## Vector indexes

```51:68:src/sis/db.py
        "entities": SearchIndexModel(
            definition={
                "fields": [
                    {
                        "type": "vector",
                        "path": "embedding",
                        "numDimensions": dims,
                        "similarity": "cosine",
                    },
                    {"type": "filter", "path": "level"},
                    {"type": "filter", "path": "kind"},
                    {"type": "filter", "path": "site"},
                    {"type": "filter", "path": "sources.system"},
                ]
            },
            name=VECTOR_INDEX_NAMES["entities"],
            type="vectorSearch",
        ),
```

The vector field is `embedding`. Filter fields can be used in `$vectorSearch.filter` without a separate B-tree query. Similar indexes exist for `outages` and `itsm_records`. Creation is idempotent: list existing search indexes, create if missing, ignore error code 68 on a race.

## Running `$vectorSearch`

```142:160:src/sis/graph/repo.py
        vs_stage: dict[str, Any] = {
            "index": VECTOR_INDEX_NAMES["entities"],
            "path": "embedding",
            "queryVector": query_vec,
            "numCandidates": max(self._settings.vector_num_candidates, limit * 10),
            "limit": limit,
        }
        if vs_filter:
            vs_stage["filter"] = vs_filter

        pipeline: list[dict[str, Any]] = [
            {"$vectorSearch": vs_stage},
            {"$addFields": {"_vs_score": {"$meta": "vectorSearchScore"}}},
        ]
        results: list[tuple[EntityDocument, float]] = []
        cursor = await self._db["entities"].aggregate(pipeline)
        async for doc in cursor:
            score = float(doc.pop("_vs_score", 0.0))
            results.append((EntityDocument.model_validate(doc), score))
```

- `queryVector` is the embedding of the user's text.
- `numCandidates` is the ANN candidate pool; it should be larger than `limit`.
- `$meta: "vectorSearchScore"` copies the similarity score onto the document so Python can read it.

`AgentRetriever.retrieve` runs the same pattern against entities, outages, and problems, then sorts hits by score and optionally drops non-current freshness.

## Estimation

`RagEstimator.estimate_duration` builds query text from the outage summary plus linked ticket text, searches resolved/closed outages of the same `kind`, and keeps neighbours above `similarity_threshold`. Misaligned neighbours are excluded. Durations are combined with similarity-weighted quantiles:

```30:43:src/sis/rag/estimate.py
def weighted_quantiles(
    values: list[float],
    weights: list[float],
    quantiles: tuple[float, float, float] = (0.25, 0.50, 0.75),
) -> tuple[float, float, float]:
    """Compute similarity-weighted quantiles (P25, P50, P75)."""
    arr = np.asarray(values, dtype=float)
    w = np.asarray(weights, dtype=float)
    order = np.argsort(arr)
    arr = arr[order]
    w = np.maximum(w[order], 1e-6)
    cdf = np.cumsum(w) / np.sum(w)
    out = np.interp(list(quantiles), cdf, arr)
    return float(round(out[0], 2)), float(round(out[1], 2)), float(round(out[2], 2))
```

NumPy sorts values, builds a weighted CDF, and interpolates the requested quantiles. Confidence starts from neighbour count, mean similarity, and IQR ratio, then drops one level if inputs are stale.

If fewer than `min_similar_neighbours` remain, the estimate basis is `insufficient_history`. Planned outages can use planned window plus expected overrun.

`compute_and_store_estimates` writes `estimate_history` and updates `current_estimates` on unfrozen outages only.

A full request path is in [04-codebase-walkthroughs/04-rag-estimate.md](../04-codebase-walkthroughs/04-rag-estimate.md).

## Try this

Read `HashEmbedder.embed_one`. Why are vectors L2-normalised before they are stored? What would cosine similarity mean if they were not?

Hints: [../exercises.md](../exercises.md#03-advanced06-embeddings-vector-search-rag).

## Further reading

- [Atlas Vector Search overview](https://www.mongodb.com/docs/vector-search/)
- [`$vectorSearch` stage](https://www.mongodb.com/docs/vector-search/query/aggregation-stages/vector-search-stage/)
- [NumPy `interp`](https://numpy.org/doc/stable/reference/generated/numpy.interp.html)
- Existing notes: [../rag-estimation.md](../../rag-estimation.md)
- Next: [MCP server](07-mcp-server.md)

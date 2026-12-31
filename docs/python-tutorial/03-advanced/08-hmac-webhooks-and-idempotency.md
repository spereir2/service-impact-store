# HMAC webhooks and idempotency

Upstream systems POST change notifications to `/webhooks/netbox` and `/webhooks/servicenow`. SIS must prove the body was signed with a shared secret, ignore duplicate deliveries, and batch bursts into one micro-run. The helpers live in `src/sis/ingestion/webhooks.py`.

## Computing a signature

```21:23:src/sis/ingestion/webhooks.py
def compute_hmac_signature(body: bytes, secret: str) -> str:
    """Compute SHA-256 HMAC hex digest for webhook verification."""
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
```

HMAC-SHA256 takes a secret key and a message and produces a hex digest. The demo script uses this function to sign payloads before POST. It reads `SIS_NETBOX_WEBHOOK_SECRET` from the environment and exits if that value is empty.

## Verifying in constant time

```26:32:src/sis/ingestion/webhooks.py
def verify_hmac_signature(body: bytes, signature: str | None, secret: str) -> bool:
    """Verify an HMAC-SHA256 signature header (accepts raw hex or 'sha256=<hex>')."""
    if not signature or not secret:
        return False
    cleaned = signature.removeprefix("sha256=").strip().lower()
    expected = compute_hmac_signature(body, secret).lower()
    return hmac.compare_digest(cleaned, expected)
```

- Missing signature or secret fails closed.
- `removeprefix("sha256=")` accepts either raw hex or the common `sha256=` header form.
- `hmac.compare_digest` compares in constant time, which avoids leaking information through timing.

The FastAPI process requires non-empty `SIS_NETBOX_WEBHOOK_SECRET` and `SIS_SERVICENOW_WEBHOOK_SECRET` at startup. Both webhook routes are always served, so neither secret is optional. Worker and MCP processes do not serve these routes and do not need the secrets.

```70:74:src/sis/config.py
    # HMAC webhook secrets — required by the FastAPI process; empty means unset
    netbox_webhook_secret: str = ""
    servicenow_url: str = "http://localhost:8002"
    servicenow_token: str = ""
    servicenow_webhook_secret: str = ""
```

Both fields default to an empty string. There are no built-in values such as `dev-netbox-secret` or `dev-servicenow-secret`. A well-known default would let anyone who read the source, or guessed the published placeholder, compute a valid `X-Hook-Signature` and forge `POST /webhooks/netbox` or `POST /webhooks/servicenow` deliveries. The current settings refuse that shortcut: empty means unset, and `create_app` raises if either secret is missing.

The API verifies **before** trusting JSON:

```609:612:src/sis/api/app.py
        body = await request.body()
        if not verify_hmac_signature(body, x_hook_signature, ctx.settings.netbox_webhook_secret):
            raise HTTPException(status_code=401, detail="Invalid NetBox webhook HMAC signature")
        payload = await request.json()
```

HMAC must use the exact bytes. Parsing JSON first and re-encoding would be unsafe. After verification, `await request.json()` parses the payload. A missing, empty, or wrong signature returns 401. `tests/test_webhook_auth.py` covers those cases for both webhook routes.

## Idempotency keys

```64:73:src/sis/ingestion/webhooks.py
    def make_delivery_key(
        self,
        *,
        system: str,
        object_id: str | int,
        action: str,
        timestamp: str,
    ) -> str:
        raw = f"{system}:{object_id}:{action}:{timestamp}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()
```

The same delivery produces the same key. The key is the `_id` of a document in `webhook_idempotency`.

```104:105:src/sis/ingestion/webhooks.py
        except DuplicateKeyError:
            return WebhookEnqueueResult(accepted=False, duplicate=True, delivery_key=key)
```

A replay hits the unique `_id` and is reported as a duplicate. A TTL index deletes keys after `expires_at`, so the collection does not grow forever.

## Debouncing

```107:112:src/sis/ingestion/webhooks.py
        async with self._lock:
            self._pending.setdefault(system, []).extend(objects)
            if self._flush_task is None or self._flush_task.done():
                self._flush_task = asyncio.create_task(self._delayed_flush())

        return WebhookEnqueueResult(accepted=True, duplicate=False, delivery_key=key)
```

Accepted objects wait `webhook_debounce_seconds` (default 2.0). A burst of webhooks becomes one `ingest_source_objects(..., mode="webhook")` per system. Tests can call `flush_now` or `wait_for_flush` instead of sleeping blindly.

## Assessment idempotency

Webhook idempotency is one example. Assessment intake is another:

```84:89:src/sis/impact/assessments.py
        existing_doc = await self._db["engine_assessments"].find_one(
            {"engine_id": parsed.engine_id, "assessment_id": parsed.assessment_id}
        )
        if existing_doc is not None:
            existing_asm = EngineAssessmentDocument.model_validate(existing_doc)
            if existing_asm.payload_hash == parsed.payload_hash:
```

The same engine assessment with the same payload hash returns the existing record and `created=False`. The payload hash itself is a canonical SHA-256 of JSON with sorted keys (`src/sis/impact/parsers.py` `_hash_payload`).

## Try this

Read the NetBox webhook handler and `WebhookDebouncer.enqueue`. List the three outcomes a caller can observe: rejected, duplicate, accepted. Which HTTP status is used for a bad signature, and which JSON fields report a duplicate?

Hints: [../exercises.md](../exercises.md#03-advanced08-hmac-webhooks-and-idempotency).

## Further reading

- [hmac — Keyed-hashing for message authentication](https://docs.python.org/3/library/hmac.html)
- [hashlib — Secure hashes and message digests](https://docs.python.org/3/library/hashlib.html)
- [hmac.compare_digest](https://docs.python.org/3/library/hmac.html#hmac.compare_digest)
- Next: [Prometheus metrics](09-prometheus-metrics.md)

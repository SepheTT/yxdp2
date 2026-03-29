#!/usr/bin/env python3
"""Initialize Qdrant collection for production deployment.

Checks if the Qdrant collection exists, validates embedding dimension,
and creates/recreates the collection if needed.

Also cleans up corrupted ARQ queue keys that can block kb-worker.

Usage (inside backend container):
    python /app/scripts/init_qdrant.py

Or from host:
    docker cp scripts/init_qdrant.py <backend-container>:/tmp/init_qdrant.py
    docker exec <backend-container> python /tmp/init_qdrant.py

Options:
    --recreate    Force recreate collection even if it exists
    --skip-arq    Skip ARQ queue cleanup
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

backend_dir = Path(__file__).resolve().parent.parent / "backend"
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))
# Also try /app for container environment
if "/app" not in sys.path:
    sys.path.insert(0, "/app")


def main():
    parser = argparse.ArgumentParser(description="Initialize Qdrant collection")
    parser.add_argument("--recreate", action="store_true", help="Force recreate collection")
    parser.add_argument("--skip-arq", action="store_true", help="Skip ARQ queue cleanup")
    args = parser.parse_args()

    import httpx
    from app.core.config import get_settings

    settings = get_settings()

    # ── 1. Resolve Qdrant URL ─────────────────────────────────────
    qdrant_url = settings.qdrant_url
    if not qdrant_url:
        # Try common defaults
        for candidate in ["http://qdrant:6333", "http://127.0.0.1:6333"]:
            try:
                httpx.get(f"{candidate}/healthz", timeout=3)
                qdrant_url = candidate
                break
            except Exception:
                continue
    if not qdrant_url:
        print("ERROR: Cannot find Qdrant. Set QDRANT_URL environment variable.")
        sys.exit(1)

    print(f"Qdrant URL: {qdrant_url}")

    # ── 2. Check Qdrant health ────────────────────────────────────
    try:
        resp = httpx.get(f"{qdrant_url}/healthz", timeout=5)
        if resp.status_code == 200:
            print("Qdrant health: OK")
        else:
            print(f"ERROR: Qdrant health check failed: {resp.status_code}")
            sys.exit(1)
    except Exception as e:
        print(f"ERROR: Cannot connect to Qdrant: {e}")
        sys.exit(1)

    # ── 3. Get collection name and expected dimension ─────────────
    collection_name = getattr(settings, "qdrant_collection", None) or "pharmacy_review_chunks"
    configured_dim = int(getattr(settings, "embedding_dim", 1024))
    print(f"Collection: {collection_name}")
    print(f"Configured EMBEDDING_DIM: {configured_dim}")

    # ── 4. Probe actual embedding dimension ───────────────────────
    emb_base = getattr(settings, "embedding_api_base", "") or ""
    emb_key = getattr(settings, "embedding_api_key", "") or ""
    emb_model = getattr(settings, "embedding_model_name", "") or ""
    actual_dim = None

    if emb_base and emb_key and emb_model:
        print(f"\nProbing embedding model: {emb_model}")
        try:
            emb_url = emb_base.rstrip("/") + "/v1/embeddings" if "/v1" not in emb_base else emb_base.rstrip("/") + "/embeddings"
            resp = httpx.post(
                emb_url,
                json={"model": emb_model, "input": "dimension test"},
                headers={"Authorization": f"Bearer {emb_key}"},
                timeout=15,
            )
            if resp.status_code == 200:
                data = resp.json()
                actual_dim = len(data["data"][0]["embedding"])
                print(f"Actual embedding dimension: {actual_dim}")
                if actual_dim != configured_dim:
                    print(f"WARNING: EMBEDDING_DIM={configured_dim} in config but model returns {actual_dim}")
                    print(f"  Using actual dimension {actual_dim} for collection.")
                    print(f"  Please update EMBEDDING_DIM={actual_dim} in your .env file!")
            else:
                print(f"  Embedding probe failed ({resp.status_code}), using configured dim={configured_dim}")
        except Exception as e:
            print(f"  Embedding probe error: {e}, using configured dim={configured_dim}")
    else:
        print("\nEmbedding API not fully configured, using configured dim")

    target_dim = actual_dim or configured_dim

    # ── 5. Check existing collection ──────────────────────────────
    print(f"\nChecking collection '{collection_name}'...")
    try:
        resp = httpx.get(f"{qdrant_url}/collections/{collection_name}", timeout=5)
        if resp.status_code == 200:
            info = resp.json()
            existing_dim = info.get("result", {}).get("config", {}).get("params", {}).get("vectors", {}).get("size")
            print(f"Collection exists, current dimension: {existing_dim}")

            if existing_dim == target_dim and not args.recreate:
                print("Dimension matches. Collection is ready.")
            elif existing_dim != target_dim:
                print(f"DIMENSION MISMATCH: collection={existing_dim}, needed={target_dim}")
                print("Recreating collection...")
                httpx.delete(f"{qdrant_url}/collections/{collection_name}", timeout=10)
                _create_collection(qdrant_url, collection_name, target_dim)
                print("Collection recreated. All existing vectors are lost — reindex required.")
            elif args.recreate:
                print("Force recreating collection...")
                httpx.delete(f"{qdrant_url}/collections/{collection_name}", timeout=10)
                _create_collection(qdrant_url, collection_name, target_dim)
                print("Collection recreated. Reindex required.")
        else:
            print("Collection does not exist. Creating...")
            _create_collection(qdrant_url, collection_name, target_dim)
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            print("Collection does not exist. Creating...")
            _create_collection(qdrant_url, collection_name, target_dim)
        else:
            raise

    # ── 6. Clean up ARQ queue ─────────────────────────────────────
    if not args.skip_arq:
        print("\nCleaning ARQ queue keys...")
        try:
            redis_url = getattr(settings, "redis_url", None) or "redis://127.0.0.1:6379"
            import redis
            r = redis.from_url(redis_url)
            r.ping()

            # Check and fix corrupted keys
            cleaned = 0
            for key in r.keys("arq:*"):
                key_type = r.type(key)
                key_str = key.decode() if isinstance(key, bytes) else key
                # arq:kb_ingest and arq:queue should be lists, health-check should be strings
                if key_str.endswith(":health-check"):
                    continue
                if key_type not in (b"list", b"none", b"string"):
                    print(f"  Removing corrupted key: {key_str} (type={key_type})")
                    r.delete(key)
                    cleaned += 1

            if cleaned:
                print(f"  Cleaned {cleaned} corrupted ARQ keys")
            else:
                print("  ARQ queue keys OK")
        except Exception as e:
            print(f"  ARQ cleanup skipped: {e}")

    # ── 7. Check for pending KB documents ─────────────────────────
    print("\nChecking pending KB documents...")
    try:
        import psycopg
        from psycopg.rows import dict_row
        conn = psycopg.connect(settings.pg_dsn, row_factory=dict_row)
        row = conn.execute(
            "SELECT count(*) as cnt FROM kb_documents WHERE index_status IN ('queued','pending','failed')"
        ).fetchone()
        pending = row["cnt"] if row else 0
        if pending > 0:
            print(f"  {pending} documents need indexing.")
            print(f"  To reindex: in KB page click 'reindex', or run reindex_kb.py")
        else:
            print("  All documents indexed.")
        conn.close()
    except Exception as e:
        print(f"  DB check skipped: {e}")

    print("\nDone!")


def _create_collection(qdrant_url: str, name: str, dim: int):
    import httpx
    body = {"vectors": {"size": dim, "distance": "Cosine"}}
    resp = httpx.put(f"{qdrant_url}/collections/{name}", json=body, timeout=10)
    if resp.status_code == 200:
        print(f"  Created collection '{name}' with dimension {dim}")
    else:
        print(f"  ERROR creating collection: {resp.status_code} {resp.text}")
        sys.exit(1)


if __name__ == "__main__":
    main()

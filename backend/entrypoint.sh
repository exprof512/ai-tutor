#!/bin/sh
# =============================================================================
# ExamTutor backend container entrypoint (POSIX sh, python:3.12-slim).
#
# Steps:
#   1. wait for PostgreSQL to accept connections (asyncpg, retries up to
#      DB_WAIT_TIMEOUT_SECONDS);
#   2. alembic upgrade head (unless RUN_MIGRATIONS=false);
#   3. idempotent content seed if SEED_ON_STARTUP=true (then disables the
#      duplicate lifespan seed inside uvicorn);
#   4. optional idempotent RAG ingest if INGEST_RAG_ON_STARTUP=true
#      (waits for Qdrant; failure is non-fatal by default — RAG_INGEST_FAIL_OPEN);
#   5. exec uvicorn (signal handling stays with uvicorn / tini via compose init).
#
# NOTE: Docker is unavailable in the DSH lab; this script was reviewed and
# syntax-checked (sh -n) but not executed inside a container.
# =============================================================================
set -eu

cd /app

log() {
    printf '[entrypoint] %s\n' "$*"
}

# --- 1. PostgreSQL readiness -------------------------------------------------
wait_for_database() {
    python - <<'PY'
import asyncio
import os
import sys
import time

url = (os.environ.get("DATABASE_URL") or "").strip()
if not url:
    print("[entrypoint] DATABASE_URL is empty - skipping PostgreSQL wait", flush=True)
    sys.exit(0)
if not url.startswith(("postgresql://", "postgresql+asyncpg://", "postgresql+psycopg://", "postgres://")):
    print(f"[entrypoint] DATABASE_URL is not PostgreSQL ({url.split(':', 1)[0]}) - skipping wait", flush=True)
    sys.exit(0)

dsn = url.replace("postgresql+asyncpg://", "postgresql://", 1).replace("postgresql+psycopg://", "postgresql://", 1)

try:
    import asyncpg
except ImportError as exc:  # pragma: no cover - dependency is in requirements.txt
    print(f"[entrypoint] asyncpg is not installed: {exc}", flush=True)
    sys.exit(1)

try:
    timeout = float(os.environ.get("DB_WAIT_TIMEOUT_SECONDS", "60"))
except ValueError:
    timeout = 60.0


async def main() -> bool:
    deadline = time.monotonic() + timeout
    attempt = 0
    while True:
        attempt += 1
        try:
            conn = await asyncpg.connect(dsn=dsn, timeout=5)
            try:
                await conn.fetchval("SELECT 1")
            finally:
                await conn.close()
            print(f"[entrypoint] PostgreSQL is ready (attempt {attempt})", flush=True)
            return True
        except Exception as exc:  # noqa: BLE001 - retry any connection error
            last = f"{type(exc).__name__}: {exc}"
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                print(f"[entrypoint] PostgreSQL not ready after {timeout:.0f}s: {last}", flush=True)
                return False
            wait = min(2.0, remaining)
            print(f"[entrypoint] waiting for PostgreSQL ({wait:.1f}s, attempt {attempt}): {last}", flush=True)
            await asyncio.sleep(wait)


raise SystemExit(0 if asyncio.run(main()) else 1)
PY
}

# --- HTTP readiness helper (used for Qdrant before RAG ingest) ---------------
wait_for_http() {
    python - "$1" "${2:-60}" <<'PY'
import sys
import time
import urllib.request

url = sys.argv[1]
try:
    timeout = float(sys.argv[2]) if len(sys.argv) > 2 else 60.0
except ValueError:
    timeout = 60.0

deadline = time.monotonic() + timeout
last = "no attempt"
while True:
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            if 200 <= resp.status < 300:
                print(f"[entrypoint] {url} is ready (HTTP {resp.status})", flush=True)
                sys.exit(0)
            last = f"HTTP {resp.status}"
    except Exception as exc:  # noqa: BLE001
        last = f"{type(exc).__name__}: {exc}"
    if time.monotonic() >= deadline:
        print(f"[entrypoint] {url} not ready after {timeout:.0f}s: {last}", flush=True)
        sys.exit(1)
    time.sleep(2)
PY
}

log "Starting ExamTutor backend (APP_ENV=${APP_ENV:-development}, AI_PROVIDER=${AI_PROVIDER:-deepseek}, EMBEDDING_PROVIDER=${EMBEDDING_PROVIDER:-hash})"

log "Waiting for PostgreSQL ..."
wait_for_database

# --- 2. Migrations -----------------------------------------------------------
if [ "${RUN_MIGRATIONS:-true}" = "true" ]; then
    log "Applying migrations: python -m alembic upgrade head"
    python -m alembic upgrade head
else
    log "RUN_MIGRATIONS=${RUN_MIGRATIONS:-false} - skipping migrations"
fi

# --- 3. Content seed ---------------------------------------------------------
if [ "${SEED_ON_STARTUP:-false}" = "true" ]; then
    log "Seeding content (idempotent): python -m scripts.seed_content"
    python -m scripts.seed_content
    # The lifespan in app.main would seed again; the entrypoint just did it.
    SEED_ON_STARTUP=false
    export SEED_ON_STARTUP
    log "Content seed finished; SEED_ON_STARTUP disabled for the API process"
else
    log "SEED_ON_STARTUP=${SEED_ON_STARTUP:-false} - skipping content seed"
fi

# --- 4. Optional RAG ingest ---------------------------------------------------
if [ "${INGEST_RAG_ON_STARTUP:-false}" = "true" ]; then
    if [ ! -f scripts/ingest_fipi.py ]; then
        log "WARN: scripts/ingest_fipi.py not found - skipping RAG ingest"
    else
        if [ -n "${QDRANT_URL:-}" ]; then
            log "Waiting for Qdrant at ${QDRANT_URL} ..."
            if ! wait_for_http "${QDRANT_URL%/}/readyz" "${QDRANT_WAIT_TIMEOUT_SECONDS:-60}"; then
                log "WARN: Qdrant is not ready - RAG ingest may fail"
            fi
        fi
        log "Ingesting FIPI/RAG corpus (idempotent; fastembed may download the model) ..."
        rc=0
        python -m scripts.ingest_fipi || rc=$?
        if [ "$rc" -eq 0 ]; then
            log "RAG ingest finished"
        elif [ "${RAG_INGEST_FAIL_OPEN:-true}" = "true" ]; then
            log "WARN: RAG ingest failed (exit $rc) - continuing startup because RAG_INGEST_FAIL_OPEN=true"
        else
            log "ERROR: RAG ingest failed (exit $rc) - aborting because RAG_INGEST_FAIL_OPEN=false"
            exit "$rc"
        fi
    fi
else
    log "INGEST_RAG_ON_STARTUP=${INGEST_RAG_ON_STARTUP:-false} - skipping RAG ingest"
    log "  (run manually: docker compose exec backend python -m scripts.ingest_fipi)"
fi

# --- 5. Hand over to uvicorn --------------------------------------------------
log "Starting API: $*"
exec "$@"

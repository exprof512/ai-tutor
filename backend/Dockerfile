# syntax=docker/dockerfile:1.7
# =============================================================================
# ExamTutor backend — production-like image (FastAPI + uvicorn + alembic)
# Python 3.12-slim, unprivileged user (uid/gid 10001), no curl needed.
#
# STATIC ONLY in the DSH lab: Docker is not installed here, so this image was
# NOT built. See docs/DEPLOYMENT.md / docs/ENVIRONMENT.md for limitations.
# =============================================================================
FROM python:3.12-slim

# - PYTHONDONTWRITEBYTECODE/PYTHONUNBUFFERED: clean container logs
# - HOME/XDG_CACHE_HOME: fastembed/HuggingFace caches go to /home/app/.cache
#   (mounted as the `modelcache` named volume in docker-compose.yml).
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HOME=/home/app \
    XDG_CACHE_HOME=/home/app/.cache

# Create the unprivileged runtime user first (fixed UID/GID for volume ownership).
RUN groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid app --create-home --home-dir /home/app --shell /usr/sbin/nologin app

WORKDIR /app

# Dependencies before source code for better layer caching.
# All runtime dependencies ship manylinux wheels for CPython 3.12 on amd64/arm64
# (asyncpg, argon2-cffi-bindings, onnxruntime via fastembed), so no compiler is
# installed. If a future dependency needs building from source, add a temporary
# `build-essential` layer and purge it, or use a multi-stage builder image.
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Application source (same layout as the repository backend/ directory).
COPY --chown=app:app alembic.ini ./
COPY --chown=app:app migrations ./migrations
COPY --chown=app:app app ./app
COPY --chown=app:app scripts ./scripts
COPY --chown=app:app content ./content
COPY --chown=app:app admin_web ./admin_web
COPY entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod 0755 /usr/local/bin/entrypoint.sh \
 && mkdir -p /home/app/.cache/fastembed /app/.qdrant_local /app/data/uploads \
 && chown -R app:app /home/app /app

# Run as non-root. Do not switch back to root in the entrypoint.
USER app

EXPOSE 8000

# Liveness probe: /healthz has no dependencies. Compose redefines this
# healthcheck explicitly (urllib is available; curl is not installed).
HEALTHCHECK --interval=15s --timeout=5s --start-period=45s --retries=5 \
    CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3).status == 200 else 1)"]

# entrypoint.sh waits for PostgreSQL, runs alembic upgrade head, optional seed
# and RAG ingest, then `exec "$@"`.
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]

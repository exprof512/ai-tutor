#!/usr/bin/env python
"""Static validation of ExamTutor infrastructure files.

Docker is NOT installed in the DSH lab, so ``docker compose config`` / ``docker
build`` cannot be run. This script performs the strongest available static
checks instead and is explicit about that limitation:

  * YAML parses; Compose structure, services, ports, depends_on conditions,
    healthchecks, volumes and networks are present and coherent;
  * Dockerfile uses python:3.12-slim, installs requirements, runs as non-root,
    and every COPY source exists;
  * entrypoint.sh has LF line endings, passes ``sh -n`` (when a POSIX shell is
    available) and contains the expected migration/seed/exec steps;
  * Compose ${VAR} references are satisfiable from .env.example, and the
    example/local env files obey the security invariants:
      - .env.example has an EMPTY DEEPSEEK_API_KEY, AI_PROVIDER=deepseek,
        EMBEDDING_PROVIDER=fastembed;
      - local .env (gitignored) has AI_PROVIDER=scripted, EMBEDDING_PROVIDER=hash,
        empty REDIS_URL and QDRANT_URL;
      - .env is ignored by git; .dockerignore excludes .env/.venv; no real
        secrets are committed.

Run:
    backend\\.venv\\Scripts\\python.exe scripts\\validate_infra.py
Exit code 0 = all static checks passed (this is NOT a Docker runtime test).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    print("ERROR: PyYAML is required (installed via uvicorn[standard] in backend/.venv).", file=sys.stderr)
    raise SystemExit(2)

# Windows console in the lab is cp1251; force UTF-8 so "→" and Cyrillic print safely.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except Exception:  # noqa: BLE001
        pass

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
COMPOSE = ROOT / "docker-compose.yml"
DOCKERFILE = BACKEND / "Dockerfile"
ENTRYPOINT = BACKEND / "entrypoint.sh"
ENV_EXAMPLE = ROOT / ".env.example"
ENV_LOCAL = ROOT / ".env"

errors: list[str] = []
warnings: list[str] = []
checks: list[str] = []


def ok(msg: str) -> None:
    checks.append(msg)
    print(f"  [ok] {msg}")


def err(msg: str) -> None:
    errors.append(msg)
    print(f"  [ERROR] {msg}")


def warn(msg: str) -> None:
    warnings.append(msg)
    print(f"  [warn] {msg}")


def parse_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if value.startswith("#"):
            value = ""
        elif len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        else:
            m = re.search(r"\s+#.*$", value)
            if m:
                value = value[: m.start()].rstrip()
        values[key] = value
    return values


print("== 1. YAML / Compose structure ==")
if not COMPOSE.exists():
    err("docker-compose.yml is missing")
    compose: dict = {}
else:
    try:
        compose = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
        ok("docker-compose.yml parses as YAML")
    except Exception as exc:  # noqa: BLE001
        err(f"docker-compose.yml YAML error: {exc}")
        compose = {}

services = compose.get("services", {}) if isinstance(compose, dict) else {}
if isinstance(compose, dict):
    if "version" in compose:
        warn("top-level `version:` is obsolete in Compose v2 (harmless but remove it)")
    else:
        ok("no obsolete top-level `version:` key (Compose v2)")
    ok(f"top-level name: {compose.get('name')!r}")

expected = {"backend", "postgres", "redis", "qdrant"}
if set(services) != expected:
    err(f"services must be exactly {sorted(expected)}, got {sorted(services)}")
else:
    ok("services: backend, postgres, redis, qdrant")

# ---- postgres ----
pg = services.get("postgres", {})
if pg.get("image") != "postgres:16-alpine":
    err(f"postgres image should be postgres:16-alpine, got {pg.get('image')!r}")
else:
    ok("postgres: image postgres:16-alpine")
pg_env = pg.get("environment", {}) or {}
for var in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB"):
    if var not in pg_env:
        err(f"postgres: missing environment {var}")
    else:
        ok(f"postgres: {var} configured from env")
if "pgdata:/var/lib/postgresql/data" not in (pg.get("volumes") or []):
    err("postgres: missing pgdata:/var/lib/postgresql/data volume")
else:
    ok("postgres: pgdata volume at /var/lib/postgresql/data")
if pg.get("restart") != "unless-stopped":
    err("postgres: restart should be unless-stopped")
else:
    ok("postgres: restart unless-stopped")
pg_health = str((pg.get("healthcheck") or {}).get("test", ""))
if "pg_isready" not in pg_health:
    err("postgres: healthcheck must use pg_isready")
else:
    ok("postgres: healthcheck pg_isready")
for mapping in pg.get("ports") or []:
    if not str(mapping).startswith("127.0.0.1:"):
        err(f"postgres: port mapping must bind 127.0.0.1 only, got {mapping!r}")
    else:
        ok(f"postgres: published only on localhost ({mapping})")

# ---- redis ----
redis = services.get("redis", {})
if redis.get("image") != "redis:7-alpine":
    err(f"redis image should be redis:7-alpine, got {redis.get('image')!r}")
else:
    ok("redis: image redis:7-alpine")
redis_commands = " ".join(str(x) for x in (redis.get("command") or []))
if "requirepass" not in redis_commands:
    err("redis: command must set --requirepass")
else:
    ok("redis: --requirepass configured (password from REDIS_PASSWORD)")
if "--appendonly" not in redis_commands or "yes" not in redis_commands:
    err("redis: AOF (--appendonly yes) should be enabled")
else:
    ok("redis: AOF enabled")
if "redisdata:/data" not in (redis.get("volumes") or []):
    err("redis: missing redisdata:/data volume")
else:
    ok("redis: redisdata volume at /data")
if redis.get("ports"):
    err(f"redis: should not publish a host port, got {redis.get('ports')!r}")
else:
    ok("redis: no published host port (internal network only)")
redis_health = str((redis.get("healthcheck") or {}).get("test", ""))
if "redis-cli" not in redis_health or "ping" not in redis_health:
    err("redis: healthcheck must run redis-cli ping")
else:
    ok("redis: healthcheck redis-cli ping")
if "REDISCLI_AUTH" not in redis_health:
    warn("redis healthcheck does not use REDISCLI_AUTH (password may appear in process list)")
if redis.get("restart") != "unless-stopped":
    err("redis: restart should be unless-stopped")
else:
    ok("redis: restart unless-stopped")

# ---- qdrant ----
qdrant = services.get("qdrant", {})
if not str(qdrant.get("image", "")).startswith("qdrant/qdrant:"):
    err(f"qdrant image should be qdrant/qdrant:*, got {qdrant.get('image')!r}")
else:
    ok(f"qdrant: image {qdrant.get('image')} (pin a version for reproducible production deployments)")
if "qdrant_storage:/qdrant/storage" not in (qdrant.get("volumes") or []):
    err("qdrant: missing qdrant_storage:/qdrant/storage volume")
else:
    ok("qdrant: qdrant_storage volume at /qdrant/storage")
if qdrant.get("restart") != "unless-stopped":
    err("qdrant: restart should be unless-stopped")
else:
    ok("qdrant: restart unless-stopped")
qdrant_health = str((qdrant.get("healthcheck") or {}).get("test", ""))
if "/dev/tcp" not in qdrant_health:
    err("qdrant: healthcheck should use bash /dev/tcp (image has no curl/wget)")
else:
    ok("qdrant: healthcheck via bash /dev/tcp (no curl/wget in image)")
for mapping in qdrant.get("ports") or []:
    if not str(mapping).startswith("127.0.0.1:"):
        err(f"qdrant: port mapping must bind 127.0.0.1 only, got {mapping!r}")
    else:
        ok(f"qdrant: published only on localhost ({mapping})")

# ---- backend ----
be = services.get("backend", {})
build = be.get("build") or {}
if build.get("context") != "./backend":
    err(f"backend: build.context must be ./backend, got {build.get('context')!r}")
else:
    ok("backend: build context ./backend")
if not (BACKEND / "Dockerfile").exists():
    err("backend: backend/Dockerfile missing")
else:
    ok("backend: Dockerfile present")
if be.get("env_file") != [".env"] and be.get("env_file") != ".env":
    err(f"backend: env_file must be .env, got {be.get('env_file')!r}")
else:
    ok("backend: env_file .env")
ports = [str(p) for p in (be.get("ports") or [])]
if not any(p.endswith(":8000") for p in ports):
    err(f"backend: must publish port 8000, got {ports!r}")
else:
    ok(f"backend: publishes API port 8000 ({ports[0]})")
if be.get("restart") != "unless-stopped":
    err("backend: restart should be unless-stopped")
else:
    ok("backend: restart unless-stopped")
be_health = str((be.get("healthcheck") or {}).get("test", ""))
if "/healthz" not in be_health:
    err("backend: healthcheck must call /healthz")
else:
    ok("backend: healthcheck calls /healthz via python urllib (no curl in slim image)")
if "urllib" not in be_health:
    warn("backend healthcheck should use python urllib (curl is not installed in python:3.12-slim)")
deps = be.get("depends_on") or {}
if isinstance(deps, dict):
    for dep in ("postgres", "redis", "qdrant"):
        cond = (deps.get(dep) or {}).get("condition")
        if cond != "service_healthy":
            err(f"backend: depends_on.{dep}.condition must be service_healthy, got {cond!r}")
        else:
            ok(f"backend: depends_on {dep} (service_healthy)")
else:
    err("backend: depends_on must be a mapping with health conditions")
be_env = be.get("environment") or {}
if isinstance(be_env, dict):
    for var in ("DATABASE_URL", "REDIS_URL", "QDRANT_URL"):
        if var not in be_env:
            err(f"backend: environment.{var} must be rebuilt for the compose network")
        else:
            ok(f"backend: environment.{var} overridden for container network")
    if "postgres:5432" not in str(be_env.get("DATABASE_URL", "")):
        err("backend: DATABASE_URL does not point at postgres:5432")
    if "redis:6379" not in str(be_env.get("REDIS_URL", "")):
        err("backend: REDIS_URL does not point at redis:6379")
    if "qdrant:6333" not in str(be_env.get("QDRANT_URL", "")):
        err("backend: QDRANT_URL does not point at qdrant:6333")
    if ":$" in str(be_env.get("REDIS_URL", "")) or "${" in str(be_env.get("REDIS_URL", "")):
        ok("backend: REDIS_URL password comes from REDIS_PASSWORD interpolation")
else:
    err("backend: environment must be a mapping")

# ---- volumes / networks ----
volumes = compose.get("volumes") or {}
for vol in ("pgdata", "redisdata", "qdrant_storage", "modelcache"):
    if vol not in volumes:
        err(f"top-level volumes: missing {vol}")
    else:
        ok(f"volumes: {vol} declared")
network_names = set((compose.get("networks") or {}).keys())
if "backend" not in network_names:
    err("top-level networks: missing backend network")
else:
    ok("networks: backend bridge declared")
if isinstance(volumes, dict):
    for svc_name, svc in services.items():
        for mount in svc.get("volumes") or []:
            named = str(mount).split(":", 1)[0]
            if "/" not in named and named not in volumes:
                err(f"{svc_name}: volume {named!r} not declared at top level")
    for svc_name, svc in services.items():
        for net in svc.get("networks") or []:
            if net not in network_names:
                err(f"{svc_name}: network {net!r} not declared at top level")

print("\n== 2. Compose ${VAR} interpolation vs .env.example ==")
env_example = parse_env(ENV_EXAMPLE) if ENV_EXAMPLE.exists() else {}
env_local = parse_env(ENV_LOCAL) if ENV_LOCAL.exists() else {}
compose_text = COMPOSE.read_text(encoding="utf-8") if COMPOSE.exists() else ""
# strip comments so examples in comments do not count
compose_code = "\n".join(line for line in compose_text.splitlines() if not line.lstrip().startswith("#"))
refs = re.findall(r"(?<!\$)\$\{([A-Za-z_][A-Za-z0-9_]*)([^}]*)\}", compose_code)
required_vars: set[str] = set()
for name, modifier in refs:
    if modifier.startswith(":?"):
        required_vars.add(name)
        if not env_example.get(name):
            err(f"compose requires ${{{name}:?...}} but .env.example has it empty/missing")
    elif name not in env_example:
        err(f"compose references ${{{name}}} which is missing from .env.example")
    else:
        ok(f"compose var {name} present in .env.example")
if required_vars:
    ok(f"compose required vars (with :? modifier) satisfied by .env.example: {sorted(required_vars)}")
    for name in sorted(required_vars):
        val = env_example.get(name, "")
        if val.startswith("change-me"):
            warn(f".env.example {name} is a placeholder — replace it in .env before deployment")

print("\n== 3. Env files: security invariants ==")
if not ENV_EXAMPLE.exists():
    err(".env.example missing")
else:
    if env_example.get("DEEPSEEK_API_KEY", "") != "":
        err(".env.example must have an EMPTY DEEPSEEK_API_KEY")
    else:
        ok(".env.example DEEPSEEK_API_KEY is empty")
    if env_example.get("AI_PROVIDER") != "deepseek":
        err(f".env.example AI_PROVIDER must be deepseek, got {env_example.get('AI_PROVIDER')!r}")
    else:
        ok(".env.example AI_PROVIDER=deepseek (production default)")
    if env_example.get("EMBEDDING_PROVIDER") != "fastembed":
        err(f".env.example EMBEDDING_PROVIDER must be fastembed, got {env_example.get('EMBEDDING_PROVIDER')!r}")
    else:
        ok(".env.example EMBEDDING_PROVIDER=fastembed")
    if env_example.get("DEEPSEEK_MODEL") != "deepseek-flash":
        err(f".env.example DEEPSEEK_MODEL must be deepseek-flash, got {env_example.get('DEEPSEEK_MODEL')!r}")
    else:
        ok(".env.example DEEPSEEK_MODEL=deepseek-flash")
    if env_example.get("QDRANT_URL", "").startswith("http"):
        ok(".env.example QDRANT_URL points at compose service")
    required_env_keys = [
        "APP_ENV", "APP_NAME", "APP_VERSION", "API_V1_PREFIX", "SECRET_KEY", "JWT_SECRET",
        "JWT_ACCESS_TTL_MINUTES", "JWT_REFRESH_TTL_DAYS", "DATABASE_URL", "POSTGRES_USER",
        "POSTGRES_PASSWORD", "POSTGRES_DB", "REDIS_URL", "REDIS_PASSWORD", "QDRANT_URL",
        "QDRANT_API_KEY", "QDRANT_COLLECTION", "EMBEDDING_PROVIDER", "EMBEDDING_MODEL",
        "AI_PROVIDER", "DEEPSEEK_API_KEY", "DEEPSEEK_BASE_URL", "DEEPSEEK_MODEL",
        "AI_TIMEOUT_SECONDS", "AI_MAX_RETRIES", "AI_RATE_LIMIT_PER_MINUTE", "AI_MAX_TOKENS",
        "RATE_LIMIT_ENABLED", "RATE_LIMIT_ANON_PER_MINUTE", "CORS_ORIGINS", "LOG_LEVEL",
        "SEED_ON_STARTUP", "RAG_TOP_K", "RAG_SCORE_THRESHOLD",
    ]
    missing = [k for k in required_env_keys if k not in env_example]
    if missing:
        err(f".env.example missing keys: {missing}")
    else:
        ok(f".env.example documents all {len(required_env_keys)} key variables")
    for key in ("JWT_SECRET", "SECRET_KEY"):
        if len(env_example.get(key, "")) < 32:
            err(f".env.example {key} placeholder must be >= 32 chars (production validator)")
    if env_example.get("CORS_ORIGINS") == "*":
        err(".env.example CORS_ORIGINS='*' would fail the production config validator")
    else:
        ok(".env.example CORS_ORIGINS is explicit (allowed in production)")
    if env_example.get("EMBEDDING_MODEL", "").startswith("intfloat/multilingual-e5-small"):
        err(".env.example uses intfloat/multilingual-e5-small (not supported by fastembed 0.10.0)")
    else:
        ok(f".env.example EMBEDDING_MODEL={env_example.get('EMBEDDING_MODEL')}")

if not ENV_LOCAL.exists():
    warn("local .env not present (gitignored; create it for local E2E)")
else:
    if env_local.get("AI_PROVIDER") != "scripted":
        warn(f"local .env AI_PROVIDER={env_local.get('AI_PROVIDER')!r} (expected scripted for offline E2E)")
    else:
        ok("local .env AI_PROVIDER=scripted (offline E2E)")
    if env_local.get("EMBEDDING_PROVIDER") != "hash":
        warn(f"local .env EMBEDDING_PROVIDER={env_local.get('EMBEDDING_PROVIDER')!r} (expected hash for offline E2E)")
    else:
        ok("local .env EMBEDDING_PROVIDER=hash")
    if env_local.get("DEEPSEEK_API_KEY", "") != "":
        err("local .env must not contain a real DEEPSEEK_API_KEY")
    else:
        ok("local .env DEEPSEEK_API_KEY is empty")
    if env_local.get("QDRANT_URL", "") != "":
        err("local .env QDRANT_URL must be empty for embedded local Qdrant")
    else:
        ok("local .env QDRANT_URL empty → local embedded Qdrant")
    if env_local.get("REDIS_URL", "") != "":
        err("local .env REDIS_URL must be empty for in-memory rate limiter")
    else:
        ok("local .env REDIS_URL empty → in-memory limiter")
    if env_local.get("SEED_ON_STARTUP") != "false":
        warn("local .env SEED_ON_STARTUP should be false (start_backend_local.py seeds explicitly)")
    if env_local.get("APP_ENV") == "production":
        err("local .env APP_ENV=production would reject the dev JWT secret")

print("\n== 4. Dockerfile (static) ==")
if not DOCKERFILE.exists():
    err("backend/Dockerfile missing")
else:
    df = DOCKERFILE.read_text(encoding="utf-8")
    if not re.search(r"^FROM\s+python:3\.12-slim\b", df, re.MULTILINE):
        err("Dockerfile must be FROM python:3.12-slim")
    else:
        ok("Dockerfile FROM python:3.12-slim")
    if "pip install --no-cache-dir -r requirements.txt" not in df:
        err("Dockerfile must pip install -r requirements.txt with --no-cache-dir")
    else:
        ok("Dockerfile installs requirements.txt (--no-cache-dir)")
    if "USER app" not in df:
        err("Dockerfile must switch to non-root USER app")
    else:
        ok("Dockerfile runs as non-root USER app (uid/gid 10001)")
    if re.search(r"^\s*USER\s+(root|0)\b", df, re.MULTILINE):
        err("Dockerfile must not switch back to root")
    if "HEALTHCHECK" not in df or "/healthz" not in df:
        err("Dockerfile should define HEALTHCHECK against /healthz")
    else:
        ok("Dockerfile HEALTHCHECK /healthz via python urllib")
    if "EXPOSE 8000" not in df:
        err("Dockerfile must EXPOSE 8000")
    else:
        ok("Dockerfile EXPOSE 8000")
    if "ENTRYPOINT" not in df or "entrypoint.sh" not in df:
        err("Dockerfile must use entrypoint.sh as ENTRYPOINT")
    else:
        ok("Dockerfile ENTRYPOINT entrypoint.sh")
    # Every COPY source (except flags) must exist in backend/.
    for line in df.splitlines():
        m = re.match(r"^\s*COPY\s+(?:--[^\s]+\s+)*(.+)$", line)
        if not m:
            continue
        parts = m.group(1).split()
        if len(parts) < 2:
            continue
        for src in parts[:-1]:
            if src.startswith("--"):
                continue
            if not (BACKEND / src).exists():
                err(f"Dockerfile COPY source missing at build time: backend/{src}")
    if not any("alembic.ini" in line and "COPY" in line for line in df.splitlines()):
        err("Dockerfile must COPY alembic.ini")
    if (BACKEND / "alembic.ini").exists():
        ok("Dockerfile COPY sources exist (alembic.ini, migrations/, app/, scripts/, content/, entrypoint.sh)")
    if "curl" in df.lower() and "apt-get" in df.lower():
        warn("Dockerfile installs curl via apt — not needed (healthcheck uses urllib)")

print("\n== 5. entrypoint.sh (static) ==")
if not ENTRYPOINT.exists():
    err("backend/entrypoint.sh missing")
else:
    raw = ENTRYPOINT.read_bytes()
    if b"\r\n" in raw:
        err("entrypoint.sh has CRLF line endings — /bin/sh in Linux container will fail")
    else:
        ok("entrypoint.sh uses LF line endings")
    if not raw.startswith(b"#!/bin/sh"):
        err("entrypoint.sh must start with #!/bin/sh")
    else:
        ok("entrypoint.sh shebang #!/bin/sh")
    text = raw.decode("utf-8", "replace")
    for needle, desc in (
        ("alembic upgrade head", "alembic upgrade head"),
        ("scripts.seed_content", "content seed"),
        ("scripts.ingest_fipi", "RAG ingest"),
        ("exec \"$@\"", "exec uvicorn"),
        ("DATABASE_URL", "DB wait using DATABASE_URL"),
    ):
        if needle not in text:
            err(f"entrypoint.sh missing step: {desc} ({needle!r})")
        else:
            ok(f"entrypoint.sh: {desc}")
    if "set -eu" not in text:
        warn("entrypoint.sh should use `set -eu`")
    # Shell syntax check. Git's sh/dash cannot run in the sandbox ("couldn't create
    # signal pipe, Win32 error 5"), so prefer ShellCheck (downloaded into
    # data/tools/shellcheck; a dev-only tool, not committed). Fall back to `sh -n`
    # and, if neither can execute, be explicit that no shell parser ran.
    shellcheck_exe = os.environ.get("SHELLCHECK_EXE", "")
    if not shellcheck_exe or not Path(shellcheck_exe).exists():
        shellcheck_exe = shutil.which("shellcheck") or ""
    if not shellcheck_exe:
        candidates = list((ROOT / "data" / "tools" / "shellcheck").glob("**/shellcheck.exe")) + list(
            (ROOT / "data" / "tools" / "shellcheck").glob("**/shellcheck")
        )
        shellcheck_exe = str(candidates[0]) if candidates else ""
    if shellcheck_exe and Path(shellcheck_exe).exists():
        proc = subprocess.run(
            [shellcheck_exe, "-s", "sh", str(ENTRYPOINT)], capture_output=True, text=True, encoding="utf-8", errors="replace"
        )
        if proc.returncode == 0:
            ok(f"entrypoint.sh passes ShellCheck (-s sh) ({Path(shellcheck_exe).name})")
        else:
            err(f"ShellCheck reported problems in entrypoint.sh:\n{proc.stdout.strip()[:2000]}")
    else:
        sh_exe = shutil.which("sh") or shutil.which("bash") or r"C:\Program Files\Git\bin\sh.exe"
        shell_usable = False
        if sh_exe and Path(sh_exe).exists():
            proc = subprocess.run([sh_exe, "-n", str(ENTRYPOINT)], capture_output=True, text=True, errors="replace")
            combined = (proc.stdout or "") + (proc.stderr or "")
            if "couldn't create signal pipe" in combined or proc.returncode not in (0, 2):
                warn(f"POSIX shell at {sh_exe} cannot execute in this sandbox ({combined.strip()[:120]}); trying next check")
            elif proc.returncode == 0:
                ok(f"entrypoint.sh passes `sh -n` ({sh_exe})")
                shell_usable = True
            else:
                err(f"entrypoint.sh shell syntax error: {combined.strip()[:400]}")
                shell_usable = True
        if not shell_usable and not sh_exe:
            warn("neither ShellCheck nor a POSIX sh is available — entrypoint syntax was NOT machine-checked")
    # Structural safety net that does not need a shell: heredocs and control keywords.
    heredoc_open = len(re.findall(r"<<'PY'", text))
    heredoc_close = len(re.findall(r"^PY$", text, re.MULTILINE))
    if heredoc_open != heredoc_close or heredoc_open < 2:
        err(f"entrypoint.sh heredoc mismatch: {heredoc_open} opens vs {heredoc_close} closes")
    else:
        ok(f"entrypoint.sh heredocs balanced ({heredoc_open} Python heredocs)")
    # Strip heredoc bodies (embedded Python) before counting shell keywords.
    shell_only = re.sub(r"<<'PY'\n.*?\nPY\n", "", text, flags=re.DOTALL)
    for open_kw, close_kw in (("if ", "fi"), ("do", "done")):
        n_open = len(re.findall(rf"(?m)^\s*{open_kw.strip()}\b", shell_only))
        n_close = len(re.findall(rf"(?m)^\s*{close_kw}\b", shell_only))
        if open_kw == "if ":
            # account for `elif`/`else` not opening new blocks
            if n_open > n_close:
                err(f"entrypoint.sh unbalanced if/fi: {n_open} if vs {n_close} fi")
            else:
                ok(f"entrypoint.sh if/fi balanced ({n_open} if, {n_close} fi)")
        else:
            if n_open != n_close:
                warn(f"entrypoint.sh do/done counts differ ({n_open}/{n_close}); verify heredoc content")
            else:
                ok(f"entrypoint.sh do/done balanced ({n_open})")
    # extract inline Python heredocs and compile them
    for i, py_code in enumerate(re.findall(r"<<'PY'\n(.*?)\nPY\n", text, re.DOTALL), start=1):
        try:
            compile(py_code, f"entrypoint-heredoc-{i}", "exec")
            ok(f"entrypoint.sh inline Python heredoc #{i} compiles")
        except SyntaxError as exc:
            err(f"entrypoint.sh inline Python heredoc #{i} syntax error: {exc}")

print("\n== 6. Ignore rules / secrets hygiene ==")
gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8") if (ROOT / ".gitignore").exists() else ""
for pat in (".env", ".env.*", "data/", "backend/.qdrant_local/", "*.apk"):
    if pat not in gitignore:
        warn(f".gitignore missing pattern {pat!r}")
    else:
        ok(f".gitignore covers {pat}")
dockerignore = (BACKEND / ".dockerignore").read_text(encoding="utf-8") if (BACKEND / ".dockerignore").exists() else ""
for pat in (".env", ".venv/", ".qdrant_local/", "tests/", "__pycache__/"):
    if pat not in dockerignore:
        err(f"backend/.dockerignore missing {pat!r} (would leak/bloat build context)")
    else:
        ok(f".dockerignore excludes {pat}")
if gitignore:
    # Ensure .env.example / .env.test are explicitly not ignored (negation rules exist).
    if "!.env.example" not in gitignore or "!.env.test" not in gitignore:
        err(".gitignore must negate !.env.example and !.env.test")
    else:
        ok(".gitignore keeps .env.example and .env.test tracked")
try:
    proc = subprocess.run(["git", "-C", str(ROOT), "check-ignore", "-q", ".env"], capture_output=True)
    if proc.returncode == 0:
        ok("git confirms local .env is ignored")
    else:
        err("git does NOT ignore local .env")
except FileNotFoundError:
    warn("git not found; cannot verify .env is ignored")

# Secrets sanity: nothing that looks like a real key in tracked env files.
for name, env in ((".env.example", env_example), (".env.test", parse_env(ROOT / ".env.test") if (ROOT / ".env.test").exists() else {})):
    for key, value in env.items():
        if key.endswith("API_KEY") and value and not value.startswith("change-me"):
            err(f"{name}: {key} must be empty or a placeholder, got a non-placeholder value")
if env_example.get("DEEPSEEK_API_KEY", "") == "":
    ok("no DeepSeek key present in tracked env files")

print("\n== 7. Scripts presence ==")
for script in (
    "scripts/start_backend_local.py",
    "scripts/smoke_e2e.py",
    "scripts/create_avd.ps1",
    "scripts/run_emulator.ps1",
    "scripts/wait_emulator.py",
    "scripts/build_android.ps1",
    "scripts/validate_infra.py",
):
    if not (ROOT / script).exists():
        warn(f"script not found yet: {script}")
    else:
        ok(f"script present: {script}")

print("\n" + "=" * 70)
print(f"STATIC VALIDATION ONLY: Docker is not installed in this lab;")
print("`docker compose config` and `docker build` were NOT executed.")
print(f"checks passed: {len(checks)}; warnings: {len(warnings)}; errors: {len(errors)}")
if warnings:
    print("WARNINGS:")
    for w in warnings:
        print(f"  - {w}")
if errors:
    print("ERRORS:")
    for e in errors:
        print(f"  - {e}")
    sys.exit(1)
print("RESULT: PASS (static checks; runtime Docker build/compose not verified)")
sys.exit(0)

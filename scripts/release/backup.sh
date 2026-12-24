#!/usr/bin/env bash
# =============================================================================
# ExamTutor — production backup (PostgreSQL custom dump + gzip, uploads, .env)
# =============================================================================
# Запуск на хосте (обычно root / через cron):
#   scripts/release/backup.sh
#
# Что создаётся в BACKUP_DIR (по умолчанию /var/backups/exam-tutor, mode 700):
#   <UTC timestamp>/postgres.dump.gz   pg_dump --format=custom, сжатый gzip
#   <UTC timestamp>/uploads.tar.gz     named volume uploads (/app/data/uploads)
#   <UTC timestamp>/env/<file>         копии env-файлов (mode 600; СЕКРЕТЫ!)
#   <UTC timestamp>/manifest.txt
#   <UTC timestamp>/SHA256SUMS
#   <UTC timestamp>/                    публикуется атомарным mv из .tmp_*
#
# Секреты НЕ печатаются. pg_dump выполняется ВНУТРИ контейнера postgres
# (POSTGRES_USER/POSTGRES_DB берутся из env контейнера; пароль не нужен —
# локальный сокет в официальном образе). Backup не делает `docker compose up`,
# не перезапускает и не изменяет контейнеры/данные.
#
# Конфигурация (env):
#   BACKUP_DIR=/var/backups/exam-tutor
#   BACKUP_RETENTION_DAYS=14          # старые каталоги 20??-??-??_?????? удаляются
#   BACKUP_UPLOADS=true               # false — не архивировать uploads
#   ENV_FILE=/opt/exam-tutor/.env.production
#   BACKUP_ENV_FILES="$ENV_FILE"      # список через пробел; staging: ".env .env.docker"
#   COMPOSE_FILE=<repo>/docker-compose.yml
#   COMPOSE_OVERLAY=<repo>/docker-compose.prod.yml   # пусто = без overlay (staging)
#   PROJECT_DIR=<repo>
#   POSTGRES_SERVICE=postgres
#   BACKEND_SERVICE=backend
#
# Staging-пример (базовый compose, текущая ВМ):
#   BACKUP_DIR=/var/backups/exam-tutor-staging ENV_FILE=.env.docker \
#   COMPOSE_OVERLAY= BACKUP_ENV_FILES=".env .env.docker" scripts/release/backup.sh
#
# Восстановление: scripts/release/restore.sh --backup <этот каталог> --confirm
# =============================================================================
set -Eeuo pipefail
umask 077

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/../.." && pwd)"

BACKUP_DIR="${BACKUP_DIR:-/var/backups/exam-tutor}"
BACKUP_RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-14}"
BACKUP_UPLOADS="${BACKUP_UPLOADS:-true}"
ENV_FILE="${ENV_FILE:-$REPO_ROOT/.env.production}"
BACKUP_ENV_FILES="${BACKUP_ENV_FILES:-$ENV_FILE}"
COMPOSE_FILE="${COMPOSE_FILE:-$REPO_ROOT/docker-compose.yml}"
COMPOSE_OVERLAY="${COMPOSE_OVERLAY-$REPO_ROOT/docker-compose.prod.yml}"
PROJECT_DIR="${PROJECT_DIR:-$REPO_ROOT}"
POSTGRES_SERVICE="${POSTGRES_SERVICE:-postgres}"
BACKEND_SERVICE="${BACKEND_SERVICE:-backend}"

usage() {
    cat <<'EOF'
ExamTutor backup

Usage:
  scripts/release/backup.sh [--help]

No positional arguments. Configure via environment variables:
  BACKUP_DIR              destination directory (default /var/backups/exam-tutor)
  BACKUP_RETENTION_DAYS   delete older timestamped backups (default 14)
  BACKUP_UPLOADS          true|false include uploads volume (default true)
  ENV_FILE                compose --env-file (default <repo>/.env.production)
  BACKUP_ENV_FILES        space-separated env files to copy (default $ENV_FILE)
  COMPOSE_FILE            base compose file (default <repo>/docker-compose.yml)
  COMPOSE_OVERLAY         prod overlay; empty string disables it
  PROJECT_DIR             project directory (default repo root)
  POSTGRES_SERVICE        postgres service name (default postgres)
  BACKEND_SERVICE         backend service name (default backend)

Exit codes: 0 success, 1 failure, 2 usage error.
EOF
}

log() { printf '[%s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

case "${1:-}" in
    -h|--help) usage; exit 0 ;;
    '') ;;
    *) printf 'Unknown argument: %s\n' "$1" >&2; usage >&2; exit 2 ;;
esac

[[ "$BACKUP_RETENTION_DAYS" =~ ^[0-9]+$ ]] || die "BACKUP_RETENTION_DAYS must be a positive integer"
(( BACKUP_RETENTION_DAYS >= 1 )) || die "BACKUP_RETENTION_DAYS must be >= 1"
case "$BACKUP_UPLOADS" in
    true|false) ;;
    *) die "BACKUP_UPLOADS must be 'true' or 'false'" ;;
esac

for cmd in docker gzip sha256sum find sort flock; do
    command -v "$cmd" >/dev/null 2>&1 || die "required command not found: $cmd"
done
docker compose version >/dev/null 2>&1 || die "docker compose v2 is required"

# Resolve relative paths against PROJECT_DIR (default repo root).
abs_path() {
    case "$1" in
        /*) printf '%s\n' "$1" ;;
        *)  printf '%s/%s\n' "$PROJECT_DIR" "$1" ;;
    esac
}

PROJECT_DIR="$(abs_path "$PROJECT_DIR")"
[[ -d "$PROJECT_DIR" ]] || die "project directory not found: $PROJECT_DIR"
COMPOSE_FILE="$(abs_path "$COMPOSE_FILE")"
[[ -f "$COMPOSE_FILE" ]] || die "compose file not found: $COMPOSE_FILE"
if [[ -n "$COMPOSE_OVERLAY" ]]; then
    COMPOSE_OVERLAY="$(abs_path "$COMPOSE_OVERLAY")"
    [[ -f "$COMPOSE_OVERLAY" ]] || die "compose overlay not found: $COMPOSE_OVERLAY"
fi
ENV_FILE="$(abs_path "$ENV_FILE")"
[[ -f "$ENV_FILE" ]] || die "env file not found: $ENV_FILE (set ENV_FILE)"
case "$BACKUP_DIR" in
    /*) ;;
    *) BACKUP_DIR="$PROJECT_DIR/$BACKUP_DIR" ;;
esac

COMPOSE=(docker compose --project-directory "$PROJECT_DIR" -f "$COMPOSE_FILE")
if [[ -n "$COMPOSE_OVERLAY" ]]; then
    COMPOSE+=(-f "$COMPOSE_OVERLAY")
fi
COMPOSE+=(--env-file "$ENV_FILE")

mkdir -p -- "$BACKUP_DIR"
[[ -L "$BACKUP_DIR" ]] && die "BACKUP_DIR must not be a symlink: $BACKUP_DIR"
chmod 700 -- "$BACKUP_DIR"

LOCK_FILE="$BACKUP_DIR/.backup.lock"
exec 9>"$LOCK_FILE"
flock -n 9 || die "another backup is already running (lock: $LOCK_FILE)"

# Both services must be running; never start/stop anything from a backup.
running_services="$("${COMPOSE[@]}" ps --status running --services)" \
    || die "cannot query running compose services (check compose/env configuration)"
grep -qx -- "$POSTGRES_SERVICE" <<<"$running_services" \
    || die "service '$POSTGRES_SERVICE' is not running"
if [[ "$BACKUP_UPLOADS" == "true" ]]; then
    grep -qx -- "$BACKEND_SERVICE" <<<"$running_services" \
        || die "service '$BACKEND_SERVICE' is not running (needed for uploads; set BACKUP_UPLOADS=false to skip)"
fi

# Unique UTC timestamped run directory (never overwrite an existing backup).
while :; do
    STAMP="$(date -u +%Y-%m-%d_%H%M%S)"
    RUN_DIR="$BACKUP_DIR/$STAMP"
    [[ -e "$RUN_DIR" ]] || break
    sleep 1
done

TMP_DIR="$BACKUP_DIR/.tmp_${STAMP}_$$"
cleanup() {
    if [[ -n "${TMP_DIR:-}" && -d "${TMP_DIR:-}" ]]; then
        rm -rf -- "$TMP_DIR"
    fi
}
trap cleanup EXIT
mkdir -m 700 -- "$TMP_DIR"

log "Starting ExamTutor backup -> $RUN_DIR"

# --- 1. PostgreSQL: custom format, gzip, atomic temp file ---------------------
log "pg_dump (custom format) from service '$POSTGRES_SERVICE' ..."
"${COMPOSE[@]}" exec -T "$POSTGRES_SERVICE" sh -eu -c \
    'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom --no-owner --no-privileges' \
    | gzip -c > "$TMP_DIR/postgres.dump.gz"
[[ -s "$TMP_DIR/postgres.dump.gz" ]] || die "pg_dump produced an empty dump"
gzip -t "$TMP_DIR/postgres.dump.gz" || die "gzip integrity check failed for postgres.dump.gz"
log "PostgreSQL dump OK ($(stat -c %s "$TMP_DIR/postgres.dump.gz") bytes, gzip)"

# --- 2. Uploads volume (named volume uploads -> /app/data/uploads) ------------
if [[ "$BACKUP_UPLOADS" == "true" ]]; then
    log "Archiving uploads (/app/data/uploads in '$BACKEND_SERVICE') ..."
    "${COMPOSE[@]}" exec -T "$BACKEND_SERVICE" python - > "$TMP_DIR/uploads.tar.gz" <<'PY'
import os
import sys
import tarfile

root = "/app/data/uploads"
if not os.path.isdir(root):
    sys.stderr.write("uploads directory not found in backend container: %s\n" % root)
    raise SystemExit(1)

out = sys.stdout.buffer
with tarfile.open(fileobj=out, mode="w|gz") as tf:
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        filenames.sort()
        rel = os.path.relpath(dirpath, root)
        arc_dir = "." if rel == "." else rel
        tf.add(dirpath, arcname=arc_dir, recursive=False)
        for name in filenames:
            full = os.path.join(dirpath, name)
            arc_file = name if rel == "." else os.path.join(rel, name)
            tf.add(full, arcname=arc_file, recursive=False)
PY
    [[ -s "$TMP_DIR/uploads.tar.gz" ]] || die "uploads archive is empty"
    gzip -t "$TMP_DIR/uploads.tar.gz" || die "gzip integrity check failed for uploads.tar.gz"
    log "Uploads archive OK ($(stat -c %s "$TMP_DIR/uploads.tar.gz") bytes, gzip)"
else
    log "Uploads skipped (BACKUP_UPLOADS=false)"
fi

# --- 3. Secure copy of env file(s) (mode 600; never printed) -------------------
mkdir -m 700 -- "$TMP_DIR/env"
env_copied=0
env_skipped=0
read -r -a env_list <<<"$BACKUP_ENV_FILES"
for raw_env in "${env_list[@]}"; do
    [[ -n "$raw_env" ]] || continue
    src_env="$(abs_path "$raw_env")"
    if [[ ! -f "$src_env" ]]; then
        log "WARN: env file not found, not copied: $src_env"
        env_skipped=$((env_skipped + 1))
        continue
    fi
    env_base="$(basename -- "$src_env")"
    cp -- "$src_env" "$TMP_DIR/env/$env_base"
    chmod 600 -- "$TMP_DIR/env/$env_base"
    env_copied=$((env_copied + 1))
done
[[ "$env_copied" -gt 0 ]] || die "no env files were copied (check BACKUP_ENV_FILES)"
log "Env files copied: $env_copied (skipped: $env_skipped); stored inside mode-700 backup, mode 600 files"

# --- 4. Manifest + checksums ---------------------------------------------------
uploads_note="uploads.tar.gz"
[[ "$BACKUP_UPLOADS" == "true" ]] || uploads_note="none"
{
    printf 'exam_tutor_backup=1\n'
    printf 'created_utc=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    printf 'hostname=%s\n' "$(hostname 2>/dev/null || printf 'unknown')"
    printf 'postgres_dump=postgres.dump.gz\n'
    printf 'uploads_archive=%s\n' "$uploads_note"
    printf 'env_files_copied=%s\n' "$env_copied"
} > "$TMP_DIR/manifest.txt"

checksums="$(cd -- "$TMP_DIR" && find . -type f ! -name SHA256SUMS -exec sha256sum -- {} + | LC_ALL=C sort -k2)"
printf '%s\n' "$checksums" > "$TMP_DIR/SHA256SUMS"
[[ -s "$TMP_DIR/SHA256SUMS" ]] || die "failed to create SHA256SUMS"
( cd -- "$TMP_DIR" && sha256sum --quiet -c SHA256SUMS ) || die "checksum verification of new backup failed"

# --- 5. Atomic publish ---------------------------------------------------------
mv -- "$TMP_DIR" "$RUN_DIR"
TMP_DIR=""
chmod 700 -- "$RUN_DIR"
log "Backup published: $RUN_DIR"
log "Checksums: $RUN_DIR/SHA256SUMS"
printf 'BACKUP_DIR=%s\n' "$RUN_DIR"

# --- 6. Retention (only our timestamped directories; default 14 days) ----------
removed=0
while IFS= read -r -d '' old_dir; do
    rm -rf -- "$old_dir"
    removed=$((removed + 1))
done < <(find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type d \
    -name '20??-??-??_??????' -mtime "+$BACKUP_RETENTION_DAYS" -print0)

# Remove stale temp directories left by previously failed runs (> 1 day old).
find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type d -name '.tmp_*' -mtime +1 \
    -exec rm -rf -- {} + 2>/dev/null || true

if [[ "$removed" -gt 0 ]]; then
    log "Retention: removed $removed backup(s) older than $BACKUP_RETENTION_DAYS day(s)"
else
    log "Retention: nothing to remove (keep $BACKUP_RETENTION_DAYS day(s))"
fi
log "Backup finished successfully"

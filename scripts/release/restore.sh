#!/usr/bin/env bash
# =============================================================================
# ExamTutor — restore PostgreSQL dump from a backup.sh directory (DESTRUCTIVE!)
# =============================================================================
# Требует ЯВНОГО --confirm и --backup <каталог backup.sh | postgres.dump.gz>.
#
# Что делает (по порядку):
#   1. проверяет SHA256SUMS всего бэкапа и gzip-целостность dump;
#   2. делает СТРАХОВОЧНУЮ копию текущего состояния (backup.sh) — до любых
#      изменений; при её ошибке ничего не трогает;
#   3. останавливает backend (nginx может отдавать 502 — это downtime);
#   4. DROP DATABASE ... WITH (FORCE) + CREATE DATABASE (пустая БД);
#   5. pg_restore --single-transaction --exit-on-error;
#   6. опционально --with-uploads распаковывает uploads.tar.gz в volume uploads
#      (накладывает файлы; файлы, появившиеся после бэкапа, НЕ удаляются);
#   7. запускает backend обратно (entrypoint выполнит alembic upgrade head).
#
# .env из бэкапа НЕ восстанавливается автоматически (только копируется для
# оператора; восстановление секретов — вручную, см. docs/PRODUCTION_OPS.md).
#
# НЕ запускать на живой production-БД без окна обслуживания и проверенной
# копии! Сначала протестируйте restore на отдельном стенде/копии.
# Скрипт не выполнялся на ВМ; проверен только синтаксис/ShellCheck.
#
# Usage:
#   scripts/release/restore.sh --backup /var/backups/exam-tutor/2026-12-24_033000 --confirm
#   scripts/release/restore.sh --backup <dir> --confirm --with-uploads
#   scripts/release/restore.sh --backup <dir> --confirm --skip-safety-backup
#
# Env: те же ENV_FILE, COMPOSE_FILE, COMPOSE_OVERLAY, PROJECT_DIR,
#      POSTGRES_SERVICE, BACKEND_SERVICE, BACKUP_DIR, BACKUP_ENV_FILES, что у
#      backup.sh (страховочный backup запускается с этими же переменными).
# =============================================================================
set -Eeuo pipefail
umask 077

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/../.." && pwd)"

ENV_FILE="${ENV_FILE:-$REPO_ROOT/.env.production}"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/exam-tutor}"
COMPOSE_FILE="${COMPOSE_FILE:-$REPO_ROOT/docker-compose.yml}"
COMPOSE_OVERLAY="${COMPOSE_OVERLAY-$REPO_ROOT/docker-compose.prod.yml}"
PROJECT_DIR="${PROJECT_DIR:-$REPO_ROOT}"
POSTGRES_SERVICE="${POSTGRES_SERVICE:-postgres}"
BACKEND_SERVICE="${BACKEND_SERVICE:-backend}"

BACKUP_PATH=""
CONFIRM="false"
RESTORE_UPLOADS="false"
SKIP_SAFETY="false"

usage() {
    cat <<'EOF'
ExamTutor restore (DESTRUCTIVE: replaces the current database)

Usage:
  scripts/release/restore.sh --backup PATH --confirm [options]

Required:
  --backup PATH            backup.sh run directory, or its postgres.dump.gz
  --confirm                explicit confirmation; without it the script refuses

Options:
  --with-uploads           also extract uploads.tar.gz into the uploads volume
                           (overlay; does not delete files created after backup)
  --skip-safety-backup     DANGEROUS: only when the current DB cannot be dumped
                           (default: always create a safety backup first)
  -h, --help               show this help

Exit codes: 0 success, 1 failure (see messages), 2 usage error.
EOF
}

die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
log() { printf '[%s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"; }

while (($# > 0)); do
    case "$1" in
        --backup)
            (($# >= 2)) || { printf 'ERROR: --backup requires a path\n' >&2; exit 2; }
            BACKUP_PATH="$2"
            shift 2
            ;;
        --backup=*) BACKUP_PATH="${1#*=}"; shift ;;
        --confirm) CONFIRM="true"; shift ;;
        --with-uploads) RESTORE_UPLOADS="true"; shift ;;
        --skip-safety-backup) SKIP_SAFETY="true"; shift ;;
        -h|--help) usage; exit 0 ;;
        *) printf 'ERROR: unknown argument: %s\n' "$1" >&2; usage >&2; exit 2 ;;
    esac
done

[[ -n "$BACKUP_PATH" ]] || { printf 'ERROR: --backup PATH is required\n' >&2; usage >&2; exit 2; }
[[ "$CONFIRM" == "true" ]] || {
    printf 'ERROR: refusing to restore without --confirm (this replaces the database).\n' >&2
    usage >&2
    exit 2
}

for cmd in docker gzip sha256sum mktemp sed tail date; do
    command -v "$cmd" >/dev/null 2>&1 || die "required command not found: $cmd"
done
docker compose version >/dev/null 2>&1 || die "docker compose v2 is required"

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

COMPOSE=(docker compose --project-directory "$PROJECT_DIR" -f "$COMPOSE_FILE")
if [[ -n "$COMPOSE_OVERLAY" ]]; then
    COMPOSE+=(-f "$COMPOSE_OVERLAY")
fi
COMPOSE+=(--env-file "$ENV_FILE")

# --- 1. Resolve and verify the backup (before touching anything) --------------
if [[ -d "$BACKUP_PATH" ]]; then
    RESTORE_SRC="$(cd -- "$BACKUP_PATH" && pwd)"
    DUMP_FILE="$RESTORE_SRC/postgres.dump.gz"
elif [[ -f "$BACKUP_PATH" ]]; then
    DUMP_FILE="$(cd -- "$(dirname -- "$BACKUP_PATH")" && pwd)/$(basename -- "$BACKUP_PATH")"
    RESTORE_SRC="$(dirname -- "$DUMP_FILE")"
else
    die "backup path not found: $BACKUP_PATH"
fi
[[ -f "$DUMP_FILE" ]] || die "dump file not found: $DUMP_FILE"
[[ -s "$DUMP_FILE" ]] || die "dump file is empty: $DUMP_FILE"
[[ -f "$RESTORE_SRC/SHA256SUMS" ]] || die "SHA256SUMS not found next to the dump: $RESTORE_SRC"

log "Verifying checksums in $RESTORE_SRC ..."
( cd -- "$RESTORE_SRC" && sha256sum --quiet -c SHA256SUMS ) \
    || die "checksum verification failed; refusing to restore"

dump_base="$(basename -- "$DUMP_FILE")"
dump_listed="false"
while read -r _sum_hash sum_path; do
    [[ -n "${sum_path:-}" ]] || continue
    sum_path="${sum_path#\*}"
    if [[ "$sum_path" == "$dump_base" || "$sum_path" == "./$dump_base" ]]; then
        dump_listed="true"
        break
    fi
done < "$RESTORE_SRC/SHA256SUMS"
[[ "$dump_listed" == "true" ]] || die "dump file is not listed in SHA256SUMS: $dump_base"

gzip -t "$DUMP_FILE" || die "gzip integrity check failed: $DUMP_FILE"
log "Backup OK: $DUMP_FILE ($(stat -c %s "$DUMP_FILE") bytes, SHA-256 verified, gzip OK)"

# Postgres must already be running; restore never starts a stack on its own
# before the safety backup.
running_services="$("${COMPOSE[@]}" ps --status running --services)" \
    || die "cannot query running compose services (check compose/env configuration)"
grep -qx -- "$POSTGRES_SERVICE" <<<"$running_services" \
    || die "service '$POSTGRES_SERVICE' is not running"

if [[ "$RESTORE_UPLOADS" == "true" ]]; then
    [[ -f "$RESTORE_SRC/uploads.tar.gz" ]] \
        || die "--with-uploads requested but $RESTORE_SRC/uploads.tar.gz is missing"
    gzip -t "$RESTORE_SRC/uploads.tar.gz" \
        || die "gzip integrity check failed for uploads.tar.gz"
fi

printf '\n'
printf '=== DESTRUCTIVE RESTORE ===\n'
printf 'Source backup : %s\n' "$RESTORE_SRC"
printf 'Target project: %s\n' "$PROJECT_DIR"
printf 'Compose env   : %s\n' "$ENV_FILE"
printf 'Database will be DROPPED and recreated; backend will be stopped briefly.\n'
printf '===========================\n\n'

SAFETY_LOG=""
SAFETY_DIR=""
cleanup() {
    if [[ -n "${SAFETY_LOG:-}" && -f "${SAFETY_LOG:-}" ]]; then
        rm -f -- "$SAFETY_LOG"
    fi
}
trap cleanup EXIT

# --- 2. Safety backup of the CURRENT state (before any destructive action) ----
if [[ "$SKIP_SAFETY" == "true" ]]; then
    printf 'WARNING: --skip-safety-backup: safety backup is DISABLED (not recommended).\n' >&2
else
    SAFETY_LOG="$(mktemp "${TMPDIR:-/tmp}/examtutor-safety.XXXXXX")"
    log "Creating safety backup of current state (must succeed before any change) ..."
    if ! bash "$SCRIPT_DIR/backup.sh" >"$SAFETY_LOG" 2>&1; then
        cat -- "$SAFETY_LOG" >&2
        die "safety backup failed; nothing was changed"
    fi
    cat -- "$SAFETY_LOG"
    SAFETY_DIR="$(sed -n 's/^BACKUP_DIR=//p' "$SAFETY_LOG" | tail -n 1)"
    [[ -n "$SAFETY_DIR" ]] || SAFETY_DIR="(see backup output above)"
    log "Safety backup ready: $SAFETY_DIR"
fi

restore_failed() {
    local rc=$?
    printf '\nERROR: restore failed (exit %s).\n' "$rc" >&2
    printf 'Backend may be stopped and the database may be incomplete. Do NOT start backend until checked.\n' >&2
    if [[ -n "${SAFETY_DIR:-}" ]]; then
        printf 'Safety backup: %s\n' "$SAFETY_DIR" >&2
    fi
    printf 'Source backup: %s\n' "${RESTORE_SRC:-unknown}" >&2
    printf 'Inspect postgres logs, then retry restore (safety backup is itself a valid backup).\n' >&2
}
trap restore_failed ERR

# --- 3. Stop backend (avoid writes during DROP/restore) ------------------------
log "Stopping backend service '$BACKEND_SERVICE' (downtime; nginx may return 502) ..."
"${COMPOSE[@]}" stop "$BACKEND_SERVICE"

# --- 4. Drop + recreate the database (empty DB owned by POSTGRES_USER) ---------
log "Dropping and recreating database ..."
"${COMPOSE[@]}" exec -T "$POSTGRES_SERVICE" sh -eu <<'EOSQL'
psql -U "$POSTGRES_USER" -d postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS \"$POSTGRES_DB\" WITH (FORCE)"
psql -U "$POSTGRES_USER" -d postgres -v ON_ERROR_STOP=1 -c "CREATE DATABASE \"$POSTGRES_DB\" OWNER \"$POSTGRES_USER\" ENCODING 'UTF8' TEMPLATE template0"
EOSQL

# --- 5. Restore dump (single transaction; any SQL error aborts/rolls back) -----
log "Restoring PostgreSQL dump ..."
gzip -dc -- "$DUMP_FILE" | "${COMPOSE[@]}" exec -T "$POSTGRES_SERVICE" sh -eu -c \
    'exec pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner --no-privileges --single-transaction --exit-on-error'
log "Database restore finished."

# --- 6. Optional uploads restore (overlay; no deletion) ------------------------
if [[ "$RESTORE_UPLOADS" == "true" ]]; then
    log "Restoring uploads archive into volume uploads (overlay; existing extra files are kept) ..."
    "${COMPOSE[@]}" run --rm --no-deps -T --entrypoint python "$BACKEND_SERVICE" -c \
        'import os, sys, tarfile; os.makedirs("/app/data/uploads", exist_ok=True); tarfile.open(fileobj=sys.stdin.buffer, mode="r|gz").extractall("/app/data/uploads", filter="data"); print("uploads restored")' \
        < "$RESTORE_SRC/uploads.tar.gz"
fi

# --- 7. Start backend again (entrypoint runs alembic upgrade head) -------------
log "Starting backend service '$BACKEND_SERVICE' ..."
"${COMPOSE[@]}" up -d "$BACKEND_SERVICE"

trap - ERR
log "Restore finished. Backend is starting; verify health before closing the maintenance window."
printf 'Restored from : %s\n' "$DUMP_FILE"
if [[ -n "${SAFETY_DIR:-}" ]]; then
    printf 'Safety backup : %s\n' "$SAFETY_DIR"
fi
printf 'Next steps:\n'
printf '  - docker compose ... ps && docker compose ... logs --tail=100 backend\n'
printf '  - scripts/release/healthcheck.sh --base-url https://<DOMAIN>   (or localhost)\n'
printf '  - .env was NOT restored automatically; restore secrets manually only if intended.\n'
printf '  - uploads were %s.\n' "$([[ "$RESTORE_UPLOADS" == "true" ]] && printf 'restored (overlay)' || printf 'NOT restored (use --with-uploads to restore them)')"

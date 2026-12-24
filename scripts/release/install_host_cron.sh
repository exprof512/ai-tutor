#!/usr/bin/env bash
# =============================================================================
# ExamTutor — установка host-cron для backup / healthcheck / certbot renew
# =============================================================================
# САМ ПО СЕБЕ НИЧЕГО НЕ УСТАНАВЛИВАЕТ: без --apply только печатает план
# (dry-run). Запускать вручную на ВМ после проверки расписания и путей:
#
#   scripts/release/install_host_cron.sh                 # dry-run (ничего не пишет)
#   sudo scripts/release/install_host_cron.sh --apply    # записать /etc/cron.d/exam-tutor
#
# Что появится в /etc/cron.d/exam-tutor (root:root, 0644):
#   * backup.sh ежедневно (BACKUP_SCHEDULE, по умолчанию 03:30 UTC-время хоста);
#   * healthcheck.sh каждые 5 минут (HEALTH_SCHEDULE) → лог + exit code;
#   * certbot renew через webroot дважды в день (CERTBOT_SCHEDULE), если
#     CERTBOT_ENABLED=true (сертификат уже выпущен; nginx запущен и
#     перечитывает сертификаты каждые 6 часов — см. docker-compose.prod.yml).
#
# ВАЖНО:
#   * cron НЕ запускает docker compose up и не меняет контейнеры;
#   * установщик не запускает сам cron-демон: `systemctl enable --now cron`;
#   * время в расписании — локальное время хоста (на ВМ обычно UTC; проверьте
#     `timedatectl`); cron не поддерживает таймзоны в строках расписания;
#   * HEALTHCHECK_NOTIFY_CMD в cron не встраивается (во избежание проблем с
#     кавычками) — добавьте его вручную в строку healthcheck или используйте
#     wrapper; см. docs/PRODUCTION_OPS.md;
#   * логи cron пишутся в /var/log/exam-tutor/*.log; ротация — вручную/logrotate
#     (docs/PRODUCTION_OPS.md); docker-логи ротируются compose-драйвером;
#   * существующий /etc/cron.d/exam-tutor сохраняется как .bak.<UTC-время>
#     (файлы с точкой в имени cron игнорирует);
#   * повторный запуск идемпотентен: одинаковое содержимое не перезаписывается.
#
# Параметры (env): REPO_ROOT, BACKUP_DIR, ENV_FILE, LOG_DIR, CRON_FILE,
#   BACKUP_SCHEDULE, HEALTH_SCHEDULE, CERTBOT_SCHEDULE, CERTBOT_ENABLED,
#   HEALTHCHECK_BASE_URL, HEALTHCHECK_REQUIRE_AI, HEALTHCHECK_RESOLVE.
# =============================================================================
set -Eeuo pipefail
umask 022

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="${REPO_ROOT:-$(cd -- "$SCRIPT_DIR/../.." && pwd)}"

APPLY="false"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/exam-tutor}"
ENV_FILE="${ENV_FILE:-$REPO_ROOT/.env.production}"
LOG_DIR="${LOG_DIR:-/var/log/exam-tutor}"
CRON_FILE="${CRON_FILE:-/etc/cron.d/exam-tutor}"
BACKUP_SCHEDULE="${BACKUP_SCHEDULE:-30 3 * * *}"
HEALTH_SCHEDULE="${HEALTH_SCHEDULE:-*/5 * * * *}"
CERTBOT_SCHEDULE="${CERTBOT_SCHEDULE:-17 4,16 * * *}"
CERTBOT_ENABLED="${CERTBOT_ENABLED:-true}"
HEALTHCHECK_BASE_URL="${HEALTHCHECK_BASE_URL:-http://127.0.0.1}"
HEALTHCHECK_REQUIRE_AI="${HEALTHCHECK_REQUIRE_AI:-0}"
HEALTHCHECK_RESOLVE="${HEALTHCHECK_RESOLVE:-}"

usage() {
    cat <<'EOF'
ExamTutor host-cron installer (dry-run by default; writes nothing without --apply)

Usage:
  scripts/release/install_host_cron.sh [--apply] [--no-certbot] [--help]

  (no options)   print the /etc/cron.d/exam-tutor content and exit (dry-run)
  --apply        install/update /etc/cron.d/exam-tutor (must be root)
  --no-certbot   do not add the certbot renew job
  --help         show this help

Env overrides: REPO_ROOT, BACKUP_DIR, ENV_FILE, LOG_DIR, CRON_FILE,
  BACKUP_SCHEDULE, HEALTH_SCHEDULE, CERTBOT_SCHEDULE, CERTBOT_ENABLED,
  HEALTHCHECK_BASE_URL, HEALTHCHECK_REQUIRE_AI, HEALTHCHECK_RESOLVE.

Run `scripts/release/install_host_cron.sh` first, review the output, then
`sudo scripts/release/install_host_cron.sh --apply` and enable cron:
  sudo systemctl enable --now cron
EOF
}

die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
log() { printf '[%s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"; }

while (($# > 0)); do
    case "$1" in
        --apply) APPLY="true"; shift ;;
        --no-certbot) CERTBOT_ENABLED="false"; shift ;;
        -h|--help) usage; exit 0 ;;
        *) printf 'ERROR: unknown argument: %s\n' "$1" >&2; usage >&2; exit 2 ;;
    esac
done

truthy() {
    case "${1,,}" in
        1|true|yes|on) return 0 ;;
        *) return 1 ;;
    esac
}

# Cron-строки не должны содержать неэкранированный '%' (cron превращает его в
# перевод строки). Все пути/URL ниже проверяются на безопасный набор символов.
is_safe_value() {
    [[ "$1" =~ ^[A-Za-z0-9_./:@,=+-]+$ ]]
}

require_safe() {
    local name="$1" value="$2"
    is_safe_value "$value" || die "$name contains unsupported characters (allowed: A-Z a-z 0-9 _ . / : @ , = + -): $value"
}

validate_schedule() {
    local name="$1" value="$2"
    local -a parts=()
    read -r -a parts <<<"$value"
    ((${#parts[@]} == 5)) || die "$name must contain exactly 5 cron fields (minute hour day month weekday), got: '$value'"
    [[ "$value" =~ ^[0-9*/,\ -]+$ ]] || die "$name contains unsupported characters: '$value'"
}

validate_schedule "BACKUP_SCHEDULE" "$BACKUP_SCHEDULE"
validate_schedule "HEALTH_SCHEDULE" "$HEALTH_SCHEDULE"
if truthy "$CERTBOT_ENABLED"; then
    validate_schedule "CERTBOT_SCHEDULE" "$CERTBOT_SCHEDULE"
fi

REPO_ROOT="$(cd -- "$REPO_ROOT" 2>/dev/null && pwd)" || die "repo root not found: $REPO_ROOT"
require_safe "REPO_ROOT" "$REPO_ROOT"
require_safe "BACKUP_DIR" "$BACKUP_DIR"
require_safe "ENV_FILE" "$ENV_FILE"
require_safe "LOG_DIR" "$LOG_DIR"
require_safe "CRON_FILE" "$CRON_FILE"
require_safe "HEALTHCHECK_BASE_URL" "$HEALTHCHECK_BASE_URL"
if [[ -n "$HEALTHCHECK_RESOLVE" ]]; then
    require_safe "HEALTHCHECK_RESOLVE" "$HEALTHCHECK_RESOLVE"
fi
[[ "$HEALTHCHECK_BASE_URL" == http://* || "$HEALTHCHECK_BASE_URL" == https://* ]] \
    || die "HEALTHCHECK_BASE_URL must start with http:// or https://"

if truthy "$HEALTHCHECK_REQUIRE_AI"; then
    AI_FLAG="1"
else
    AI_FLAG="0"
fi

BACKUP_SCRIPT="$REPO_ROOT/scripts/release/backup.sh"
HEALTH_SCRIPT="$REPO_ROOT/scripts/release/healthcheck.sh"
[[ -f "$BACKUP_SCRIPT" ]] || die "backup script not found: $BACKUP_SCRIPT"
[[ -f "$HEALTH_SCRIPT" ]] || die "healthcheck script not found: $HEALTH_SCRIPT"
[[ -f "$ENV_FILE" ]] || { [[ "$APPLY" == "true" ]] && die "env file not found: $ENV_FILE"; printf 'WARN: env file not found yet: %s\n' "$ENV_FILE" >&2; }

# Single-quote values for the generated cron lines. Values passed require_safe
# above, so they contain no single quotes or shell metacharacters.
shq() { printf "'%s'" "$1"; }

# Cron environment prefix for the healthcheck line (optional --require-ai / pin).
health_prefix="HEALTHCHECK_BASE_URL=$(shq "$HEALTHCHECK_BASE_URL") HEALTHCHECK_REQUIRE_AI=$(shq "$AI_FLAG")"
if [[ -n "$HEALTHCHECK_RESOLVE" ]]; then
    health_prefix+=" HEALTHCHECK_RESOLVE=$(shq "$HEALTHCHECK_RESOLVE")"
fi

# Для staging без prod-overlay (base compose) в cron нужно явно передать пустой
# COMPOSE_OVERLAY (иначе backup.sh возьмёт docker-compose.prod.yml), а при
# нестандартном env-файле — BACKUP_ENV_FILES. В production эти переменные не
# задаются и строка backup остаётся прежней (prod overlay по умолчанию).
backup_prefix="BACKUP_DIR=$(shq "$BACKUP_DIR") ENV_FILE=$(shq "$ENV_FILE")"
if [[ -n "${COMPOSE_OVERLAY+x}" ]]; then
    backup_prefix+=" COMPOSE_OVERLAY=$(shq "$COMPOSE_OVERLAY")"
fi
if [[ -n "${BACKUP_ENV_FILES:-}" ]]; then
    backup_prefix+=" BACKUP_ENV_FILES=$(shq "$BACKUP_ENV_FILES")"
fi

render_cron() {
    cat <<EOF
# ExamTutor host cron — сгенерировано scripts/release/install_host_cron.sh.
# Не редактируйте вручную без переустановки/бэкапа; время — локальное время хоста.
# Установка: sudo install_host_cron.sh --apply; cron-демон: systemctl enable --now cron.
SHELL=/bin/bash
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
MAILTO=""

# Ежедневный backup: PostgreSQL dump + uploads + .env, retention 14 дней (backup.sh).
${BACKUP_SCHEDULE} root ${backup_prefix} bash $(shq "$BACKUP_SCRIPT") >> $(shq "$LOG_DIR/backup.log") 2>&1

# Healthcheck /healthz + /readyz (curl следует редиректу на https). Exit!=0 при сбое.
${HEALTH_SCHEDULE} root ${health_prefix} bash $(shq "$HEALTH_SCRIPT") >> $(shq "$LOG_DIR/healthcheck.log") 2>&1
EOF
    if truthy "$CERTBOT_ENABLED"; then
        cat <<EOF

# Продление Let's Encrypt через webroot (nginx запущен; certbot_www volume).
# nginx перечитывает сертификат каждые 6 часов (docker-compose.prod.yml).
${CERTBOT_SCHEDULE} root docker compose -f $(shq "$REPO_ROOT/docker-compose.yml") -f $(shq "$REPO_ROOT/docker-compose.prod.yml") --env-file $(shq "$ENV_FILE") run --rm certbot renew --webroot -w /var/www/certbot --quiet >> $(shq "$LOG_DIR/certbot.log") 2>&1
EOF
    else
        cat <<'EOF'

# certbot renew cron отключён (CERTBOT_ENABLED=false / --no-certbot).
EOF
    fi
}

CRON_CONTENT="$(render_cron)"
printf '%s\n' "$CRON_CONTENT"

if [[ "$APPLY" != "true" ]]; then
    printf '\nDRY-RUN: ничего не записано. Для установки: sudo %s --apply\n' "$0" >&2
    printf 'После установки: sudo systemctl enable --now cron; ls -l %s\n' "$CRON_FILE" >&2
    exit 0
fi

[[ "${EUID:-$(id -u)}" -eq 0 ]] || die "--apply must be run as root (use sudo)"
command -v install >/dev/null 2>&1 || die "install (coreutils) is required"
command -v cmp >/dev/null 2>&1 || die "cmp is required"
command -v mktemp >/dev/null 2>&1 || die "mktemp is required"

cron_dir="$(dirname -- "$CRON_FILE")"
[[ -d "$cron_dir" ]] || die "cron dir not found: $cron_dir"
install -d -m 0750 -- "$LOG_DIR"

tmp_file="$(mktemp "$cron_dir/.examtutor-cron.XXXXXX")"
cleanup() { rm -f -- "${tmp_file:-}"; }
trap cleanup EXIT
printf '%s\n' "$CRON_CONTENT" > "$tmp_file"
chmod 0644 -- "$tmp_file"
chown root:root -- "$tmp_file" 2>/dev/null || true

if [[ -f "$CRON_FILE" ]] && cmp -s -- "$tmp_file" "$CRON_FILE"; then
    log "Cron file already up to date: $CRON_FILE (no changes)"
else
    if [[ -f "$CRON_FILE" ]]; then
        backup_file="$CRON_FILE.bak.$(date -u +%Y%m%d_%H%M%S)"
        cp -- "$CRON_FILE" "$backup_file"
        chmod 0600 -- "$backup_file"
        log "Previous cron file saved as $backup_file"
    fi
    # mv within the same directory is atomic; filename has no dot for cron.d.
    mv -- "$tmp_file" "$CRON_FILE"
    tmp_file=""
    chmod 0644 -- "$CRON_FILE"
    log "Installed cron file: $CRON_FILE"
fi

if command -v systemctl >/dev/null 2>&1; then
    if ! systemctl is-active --quiet cron; then
        printf 'WARN: cron service is not active. Enable manually: systemctl enable --now cron\n' >&2
    fi
fi
printf 'Logs: %s/{backup,healthcheck,certbot}.log — настройте ротацию (docs/PRODUCTION_OPS.md).\n' "$LOG_DIR"

#!/usr/bin/env bash
# =============================================================================
# ExamTutor — healthcheck для cron/мониторинга: GET /healthz + GET /readyz
# =============================================================================
# Проверяет:
#   * /healthz — HTTP 200 и JSON "status":"ok";
#   * /readyz  — HTTP 200 и JSON "status":"ready" (НЕ "degraded"; API возвращает
#     200 и при degraded, поэтому проверяется тело ответа);
#   * опционально (--require-ai): "ai_configured":true в /readyz.
#
# Base URL:
#   * по умолчанию http://127.0.0.1 — на ВМ это nginx :80; для production он
#     редиректит на https://<DOMAIN>, curl следует редиректу (-L) и проверяет
#     TLS-сертификат. Для staging (HTTP на IP) редиректа нет.
#   * можно указать публичный URL: --base-url https://<DOMAIN>.
#   * если с ВМ домен не резолвится/не проходит hairpin NAT:
#       --resolve <DOMAIN>:443:127.0.0.1  (проверка локального nginx с SNI и
#       валидацией сертификата по имени домена).
#   * HEALTHCHECK_INSECURE=1 / --insecure отключает проверку сертификата —
#     только для отладки на закрытом стенде, не для cron.
#
# Выход: 0 — оба OK; 1 — ошибка health; 2 — ошибка использования/нет curl.
# Уведомления: HEALTHCHECK_NOTIFY_CMD (команда sh -c; получает отчёт на stdin
# и env HEALTHCHECK_STATUS=ok|fail, HEALTHCHECK_BASE_URL). Вызывается при
# ошибке; при HEALTHCHECK_NOTIFY_ON_SUCCESS=1 — также при успехе.
#
# Примеры:
#   scripts/release/healthcheck.sh
#   scripts/release/healthcheck.sh --base-url https://examtutor.example --require-ai
#   HEALTHCHECK_RESOLVE=examtutor.example:443:127.0.0.1 \
#     scripts/release/healthcheck.sh --base-url https://examtutor.example
#   HEALTHCHECK_NOTIFY_CMD='logger -t examtutor-health' scripts/release/healthcheck.sh
# =============================================================================
set -Eeuo pipefail

BASE_URL="${HEALTHCHECK_BASE_URL:-http://127.0.0.1}"
TIMEOUT="${HEALTHCHECK_TIMEOUT:-10}"
RETRIES="${HEALTHCHECK_RETRIES:-2}"
INSECURE="${HEALTHCHECK_INSECURE:-0}"
REQUIRE_AI="${HEALTHCHECK_REQUIRE_AI:-0}"
RESOLVE="${HEALTHCHECK_RESOLVE:-}"
NOTIFY_CMD="${HEALTHCHECK_NOTIFY_CMD:-}"
NOTIFY_ON_SUCCESS="${HEALTHCHECK_NOTIFY_ON_SUCCESS:-0}"

usage() {
    cat <<'EOF'
ExamTutor healthcheck

Usage:
  scripts/release/healthcheck.sh [options]

Options:
  --base-url URL         base URL (default $HEALTHCHECK_BASE_URL or http://127.0.0.1)
  --timeout SECONDS      per-attempt curl --max-time (default 10)
  --retries N            attempts per endpoint (default 2)
  --resolve H:P:ADDR     curl --resolve pin (e.g. examtutor.example:443:127.0.0.1)
  --insecure             disable TLS verification (debug only!)
  --require-ai           also require ai_configured=true in /readyz
  --notify-cmd CMD       shell command for notifications (overrides env)
  -h, --help             show this help

Env: HEALTHCHECK_BASE_URL, HEALTHCHECK_TIMEOUT, HEALTHCHECK_RETRIES,
     HEALTHCHECK_RESOLVE, HEALTHCHECK_INSECURE, HEALTHCHECK_REQUIRE_AI,
     HEALTHCHECK_NOTIFY_CMD, HEALTHCHECK_NOTIFY_ON_SUCCESS.

Exit codes: 0 healthy, 1 unhealthy, 2 usage/configuration error.
EOF
}

die_usage() { printf 'ERROR: %s\n' "$*" >&2; exit 2; }

while (($# > 0)); do
    case "$1" in
        --base-url)
            (($# >= 2)) || die_usage "--base-url requires a value"
            BASE_URL="$2"; shift 2 ;;
        --base-url=*) BASE_URL="${1#*=}"; shift ;;
        --timeout)
            (($# >= 2)) || die_usage "--timeout requires a value"
            TIMEOUT="$2"; shift 2 ;;
        --timeout=*) TIMEOUT="${1#*=}"; shift ;;
        --retries)
            (($# >= 2)) || die_usage "--retries requires a value"
            RETRIES="$2"; shift 2 ;;
        --retries=*) RETRIES="${1#*=}"; shift ;;
        --resolve)
            (($# >= 2)) || die_usage "--resolve requires HOST:PORT:IP"
            RESOLVE="$2"; shift 2 ;;
        --resolve=*) RESOLVE="${1#*=}"; shift ;;
        --insecure) INSECURE="1"; shift ;;
        --require-ai) REQUIRE_AI="1"; shift ;;
        --notify-cmd)
            (($# >= 2)) || die_usage "--notify-cmd requires a value"
            NOTIFY_CMD="$2"; shift 2 ;;
        --notify-cmd=*) NOTIFY_CMD="${1#*=}"; shift ;;
        -h|--help) usage; exit 0 ;;
        *) die_usage "unknown argument: $1" ;;
    esac
done

truthy() {
    case "${1,,}" in
        1|true|yes|on) return 0 ;;
        *) return 1 ;;
    esac
}

[[ "$BASE_URL" == http://* || "$BASE_URL" == https://* ]] \
    || die_usage "base URL must start with http:// or https:// (got: $BASE_URL)"
BASE_URL="${BASE_URL%/}"
[[ "$TIMEOUT" =~ ^[0-9]+$ ]] && (( TIMEOUT >= 1 )) || die_usage "timeout must be a positive integer (seconds)"
[[ "$RETRIES" =~ ^[0-9]+$ ]] && (( RETRIES >= 1 && RETRIES <= 20 )) || die_usage "retries must be an integer 1..20"
command -v curl >/dev/null 2>&1 || die_usage "curl is required"
command -v grep >/dev/null 2>&1 || die_usage "grep is required"

WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/examtutor-health.XXXXXX")"
BODY_FILE="$WORK_DIR/body"
ERR_FILE="$WORK_DIR/curl.err"
cleanup() { rm -rf -- "$WORK_DIR"; }
trap cleanup EXIT

CURL_ARGS=(
    --silent --show-error
    --location --max-redirs 5
    --proto '=http,https' --proto-redir '=http,https'
    --connect-timeout 5
    --max-time "$TIMEOUT"
    --user-agent "Examtutor-Healthcheck/1.0"
    --output "$BODY_FILE"
    --write-out '%{http_code}'
)
truthy "$INSECURE" && CURL_ARGS+=(-k)
if [[ -n "$RESOLVE" ]]; then
    CURL_ARGS+=(--resolve "$RESOLVE")
fi

REPORT=""
failures=0

# check_one LABEL PATH EXPECTED_RE JSON_REGEX_REQUIRE_AI(true|false)
check_one() {
    local label="$1"
    local path="$2"
    local want_re="$3"
    local need_ai="$4"
    local attempt=1
    local rc=0 code="" err="" line="" detail="" body_snippet=""

    while (( attempt <= RETRIES )); do
        code="$(curl "${CURL_ARGS[@]}" "${BASE_URL}${path}" 2>"$ERR_FILE")" && rc=0 || rc=$?
        if (( rc == 0 )) && [[ "$code" == "200" ]] && grep -Eq -- "$want_re" "$BODY_FILE"; then
            if [[ "$need_ai" == "true" ]] && ! grep -Eq -- '"ai_configured"[[:space:]]*:[[:space:]]*true' "$BODY_FILE"; then
                detail="HTTP 200 but ai_configured is not true"
            else
                line="OK   ${label} ${BASE_URL}${path} -> HTTP ${code} (attempt ${attempt}/${RETRIES})"
                printf '%s\n' "$line"
                REPORT+="${line}"$'\n'
                return 0
            fi
        else
            err="$(tr '\n' ' ' <"$ERR_FILE" | cut -c1-300)"
            if (( rc != 0 )); then
                detail="curl exit ${rc}: ${err:-no error text}"
            elif [[ "$code" != "200" ]]; then
                detail="HTTP ${code:-000}: ${err:-no error text}"
            else
                body_snippet="$(tr '\n' ' ' <"$BODY_FILE" | cut -c1-240)"
                detail="HTTP 200, unexpected body: ${body_snippet}"
            fi
        fi
        if (( attempt < RETRIES )); then
            sleep 2
        fi
        attempt=$((attempt + 1))
    done

    line="FAIL ${label} ${BASE_URL}${path} -> ${detail:-unknown error}"
    printf '%s\n' "$line" >&2
    REPORT+="${line}"$'\n'
    return 1
}

need_ai="false"
truthy "$REQUIRE_AI" && need_ai="true"

if ! check_one "liveness " "/healthz" '"status"[[:space:]]*:[[:space:]]*"ok"' "false"; then
    failures=$((failures + 1))
fi
if ! check_one "readiness" "/readyz" '"status"[[:space:]]*:[[:space:]]*"ready"' "$need_ai"; then
    failures=$((failures + 1))
fi

now="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
if (( failures == 0 )); then
    status="ok"
else
    status="fail"
fi

SUMMARY="[${now}] ExamTutor healthcheck status=${status} base=${BASE_URL}"$'\n'"${REPORT}"
printf '%s\n' "$SUMMARY"

notify="false"
if [[ "$status" == "fail" ]]; then
    notify="true"
elif truthy "$NOTIFY_ON_SUCCESS"; then
    notify="true"
fi
if [[ "$notify" == "true" && -n "$NOTIFY_CMD" ]]; then
    if ! printf '%s\n' "$SUMMARY" | \
        HEALTHCHECK_STATUS="$status" \
        HEALTHCHECK_BASE_URL="$BASE_URL" \
        HEALTHCHECK_RETRIES="$RETRIES" \
        HEALTHCHECK_INSECURE="$INSECURE" \
        sh -c "$NOTIFY_CMD"; then
        printf 'WARN: notification hook failed (health result unchanged)\n' >&2
    fi
fi

if (( failures == 0 )); then
    exit 0
fi
exit 1

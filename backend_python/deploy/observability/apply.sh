#!/usr/bin/env bash
# Observability for syd-brain: log-based metrics, alert policies and the uptime check on /health.
# One YAML file per metric and per policy, listed below; what each one is for is in its file.
#
# Run AFTER the code emitting those log lines is deployed, and look at --dry-run first.
# Idempotent: metrics and policies are created or updated. An existing policy (same
# displayName) is replaced by its file and keeps its notification channels; a change made to
# it in the console is lost, except the channels.
#
#   bash backend_python/deploy/observability/apply.sh --dry-run
#   NOTIFICATION_CHANNEL=projects/<p>/notificationChannels/<id> bash .../apply.sh
#
# NOTIFICATION_CHANNEL goes to the policies that have no channel yet. List the channels with:
#   gcloud beta monitoring channels list --format="value(name,displayName)"
#
# Thresholds: `__NAME__` in a policy file is replaced by NAME=<number> of THRESHOLDS_FILE
# (default docs/security/soglie-avvisi.conf, not in the repo). The same file may hold
# ENFORCED_SERVICES="<service id> ...": the Firebase services that require App Check; the two
# native alerts exist only for those.
#
# Everything is checked before the first change: a missing threshold, a policy without a
# channel or present twice stops the script with nothing touched.
#
# Dead-letter alert test (after apply): the metric only counts Cloud Run lines,
# so check the chain on the first real dead-letter, or force one in a staging
# deploy (e.g. EMAIL_MAX_ATTEMPTS=1 and an unreachable SMTP host), then confirm
# the email arrives within ~5 min and Logs Explorer shows
#   resource.labels.service_name="syd-brain" jsonPayload.event="email_dead_letter"
set -euo pipefail
cd "$(dirname "$0")"
PROJECT="${PROJECT:-chatbotluca-a8a73}"
THRESHOLDS_FILE="${THRESHOLDS_FILE:-../../../docs/security/soglie-avvisi.conf}"
# Git Bash on Windows rewrites `--path=/health` into `/C:/Program Files/Git/health`
# (the uptime check then gets a 403 and the alert fires for nothing). No effect elsewhere.
export MSYS2_ARG_CONV_EXCL='--path='

DRY_RUN=
case "${1:-}" in
  "") ;;
  --dry-run) DRY_RUN=1 ;;
  *) echo "Unknown argument: $1 (only --dry-run)" >&2; exit 2 ;;
esac

METRICS=(
  chat_ttft_ms chat_total_ms chat_llm_ms chat_queued_ms chat_turn_failed
  email_dead_letter edge_origin_rejected app_check_auth_fallback
  app_check_invalid app_check_keys_unavailable
  model_armor_scan_failed model_armor_filter_skipped model_armor_blocked
  model_armor_off model_armor_unprotected_turn
)
POLICIES=(
  alert-ttft.yaml
  alert-email-dead-letter.yaml
  alert-chat-turn-failed.yaml
  alert-cloud-run-5xx.yaml
  alert-edge-origin-rejected.yaml
  alert-uptime-health.yaml
  alert-content-check-not-running.yaml
  alert-content-check-partial.yaml
  alert-request-token-keys-unavailable.yaml
  alert-request-token-invalid.yaml
  alert-protection-settings.yaml
  alert-recaptcha-volume.yaml
  alert-firebase-unverified.yaml
)
ENFORCED_POLICIES=(alert-service-checks-off.yaml alert-service-checks-refusing.yaml)

fail() { echo "$*" >&2; exit 1; }

# run <gcloud arguments>: a command that changes something.
run() {
  if [[ -n "$DRY_RUN" ]]; then echo "  would run: gcloud $*"; else gcloud "$@"; fi
}

# ── Checks, before any change ────────────────────────────────────────────────

[[ -f "$THRESHOLDS_FILE" ]] || fail "Thresholds not found: $THRESHOLDS_FILE (set THRESHOLDS_FILE)."
declare -A VALUES=()
while IFS='=' read -r key value || [[ -n "$key" ]]; do
  [[ "$key" =~ ^[A-Z_]+$ ]] || continue
  value="${value%$'\r'}"; value="${value#\"}"; value="${value%\"}"
  VALUES[$key]="$value"
done < "$THRESHOLDS_FILE"

read -ra SERVICES <<< "${VALUES[ENFORCED_SERVICES]:-}"
if ((${#SERVICES[@]})); then
  POLICIES+=("${ENFORCED_POLICIES[@]}")
  quoted=$(printf '"%s",' "${SERVICES[@]}")
  VALUES[ENFORCED_SERVICES]="${quoted%,}"
else
  echo "ENFORCED_SERVICES is empty: ${ENFORCED_POLICIES[*]} not applied (delete the policies in the console if they exist)."
fi

RENDERED="$(mktemp -d)"
trap 'rm -rf "$RENDERED"' EXIT
declare -A NAMES=()
for file in "${POLICIES[@]}"; do
  text="$(<"$file")"
  text="${text//$'\r'/}"  # CRLF working copies on Windows
  while [[ "$text" =~ __([A-Z_]+)__ ]]; do
    key="${BASH_REMATCH[1]}"
    value="${VALUES[$key]:-}"
    case "$key" in
      UPTIME_CHECK_ID) value="@uptime@" ;;  # known only after the check exists
      ENFORCED_SERVICES) ;;
      *) [[ "$value" =~ ^[0-9]+(\.[0-9]+)?$ ]] || fail "$file: threshold $key missing or not a number in $THRESHOLDS_FILE." ;;
    esac
    text="${text//"__${key}__"/"$value"}"
  done
  printf '%s\n' "$text" > "$RENDERED/$file"
  [[ "$text" =~ (^|$'\n')displayName:\ \"([^\"]+)\" ]] || fail "$file has no displayName."
  NAMES[$file]="${BASH_REMATCH[2]}"
done

# Existing policies: displayName -> id and channels. Assigned on its own line: a gcloud
# failure here must stop the script (set -e does not fire inside a `<( ... )`).
declare -A IDS=() CHANNELS=()
read_policies() {
  local rows name id channels
  rows=$(gcloud alpha monitoring policies list --project="$PROJECT" \
    --format='value[separator="|"](displayName,name,notificationChannels.list())')
  IDS=() CHANNELS=()
  while IFS='|' read -r name id channels; do
    [[ -n "$name" ]] || continue
    channels="${channels%$'\r'}"
    if [[ -n "${IDS[$name]:-}" ]]; then IDS[$name]="twice"; else IDS[$name]="$id"; fi
    CHANNELS[$name]="${channels//;/,}"
  done <<< "$rows"
}
read_policies
for file in "${POLICIES[@]}"; do
  name="${NAMES[$file]}"
  [[ "${IDS[$name]:-}" != twice ]] || fail "Policy \"$name\" exists more than once: delete the extra ones in the console."
  [[ -n "${CHANNELS[$name]:-}${NOTIFICATION_CHANNEL:-}" ]] ||
    fail "Policy \"$name\" would have no channel: set NOTIFICATION_CHANNEL."
done

# ── Metrics ──────────────────────────────────────────────────────────────────

for spec in "${METRICS[@]}"; do
  verb=create
  if gcloud logging metrics describe "$spec" --project="$PROJECT" >/dev/null 2>&1; then verb=update; fi
  run logging metrics "$verb" "$spec" --project="$PROJECT" --config-from-file="$spec.yaml"
done

# ── Uptime check ─────────────────────────────────────────────────────────────

# On /health, created only if missing (by displayName). The service scales to
# zero and a cold start takes up to ~30 s, hence the 30 s timeout; the alert waits for two
# failed checks in a row. The check also keeps one instance warm.
UPTIME_NAME="syd-brain /health"
uptime_id() {
  local rows
  rows=$(gcloud monitoring uptime list-configs --project="$PROJECT" \
    --filter="displayName=\"$UPTIME_NAME\"" --format='value(name.basename())')
  rows="${rows%%$'\n'*}"
  echo "${rows%$'\r'}"
}
UPTIME_ID=$(uptime_id)
if [[ -z "$UPTIME_ID" ]]; then
  UPTIME_HOST=$(gcloud run services describe syd-brain --region="${REGION:-europe-west1}" \
    --project="$PROJECT" --format='value(status.url)')
  UPTIME_HOST="${UPTIME_HOST#https://}"
  UPTIME_HOST="${UPTIME_HOST%$'\r'}"
  run monitoring uptime create "$UPTIME_NAME" --project="$PROJECT" \
    --resource-type=uptime-url --resource-labels="host=$UPTIME_HOST,project_id=$PROJECT" \
    --protocol=https --path=/health --period=5 --timeout=30 --status-classes=2xx --validate-ssl=true
  if [[ -z "$DRY_RUN" ]]; then UPTIME_ID=$(uptime_id); fi
fi
[[ -n "$UPTIME_ID$DRY_RUN" ]] || fail "Uptime check \"$UPTIME_NAME\" not found."
text="$(<"$RENDERED/alert-uptime-health.yaml")"
printf '%s\n' "${text//@uptime@/"$UPTIME_ID"}" > "$RENDERED/alert-uptime-health.yaml"

# ── Policies ─────────────────────────────────────────────────────────────────

# apply_policy <file>: `update --policy-from-file` replaces the whole policy, channels included,
# so they are always sent again. `create --policy-from-file` ignores them: attached right after.
apply_policy() {
  local file="$1" name="${NAMES[$1]}" id channels
  id="${IDS[$name]:-}"
  channels="${CHANNELS[$name]:-${NOTIFICATION_CHANNEL:-}}"
  if [[ -z "$id" ]]; then
    echo "Create \"$name\" -> $channels"
    if [[ -n "$DRY_RUN" ]]; then return; fi
    id=$(gcloud alpha monitoring policies create --project="$PROJECT" \
      --policy-from-file="$RENDERED/$file" --format='value(name)') || return 1
    id="${id%$'\r'}"
    # Not created a second time if attaching the channel fails and the function is repeated.
    IDS[$name]="$id"
  else
    echo "Update \"$name\" -> $channels"
  fi
  run alpha monitoring policies update "$id" --project="$PROJECT" \
    --policy-from-file="$RENDERED/$file" --set-notification-channels="$channels" >/dev/null
}

for file in "${POLICIES[@]}"; do
  # A just-created log-based metric can take a minute to become visible to
  # Monitoring ("Cannot find metric(s) that match type"): retry before failing.
  for attempt in 1 2 3 4 5 6; do
    if apply_policy "$file"; then break; fi
    [[ "$attempt" != 6 ]] || fail "Could not apply \"${NAMES[$file]}\" after 6 attempts."
    echo "Metric not visible to Monitoring yet, retrying ($attempt/6)..."
    sleep "${RETRY_SECONDS:-15}"
  done
done

if [[ -n "$DRY_RUN" ]]; then
  echo "Dry run: nothing changed."
  exit 0
fi

# What Monitoring says now, not what was asked.
read_policies
for file in "${POLICIES[@]}"; do
  [[ -n "${CHANNELS[${NAMES[$file]}]:-}" ]] || fail "Policy \"${NAMES[$file]}\" has no notification channel."
done
echo "Done: ${#METRICS[@]} metrics and ${#POLICIES[@]} policies, each policy with a channel."

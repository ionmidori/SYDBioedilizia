# Deploy and operations scripts

This folder holds the scripts that configure the `syd-brain` Cloud Run service
and the Google Cloud resources around it. They're the source of truth for that
configuration: a value changed in the console and not here will drift. Each
script is idempotent and starts with a header that explains what it does, so
read the header before you run it.

Run them from the repository root with `gcloud` authenticated on the
`chatbotluca-a8a73` project. Unless noted, the service is `syd-brain` in
`europe-west1`.

## How a release reaches production

A push to `main` that changes `backend_python/**` starts a Cloud Build trigger
that builds the image from `backend_python/Dockerfile` and runs
`gcloud run services update --image=...`. Any other push starts no build (the
trigger's `includedFiles` filter), so a failed build is not retried by a later
frontend-only merge: run the trigger again by hand.
That command keeps every other setting of the service, so the runtime
configuration below is applied by these scripts and not by the pipeline.

The frontend deploys separately on Vercel.

## Scripts

| Script | Purpose |
| :--- | :--- |
| `cloud-run-config.sh` | Runtime settings of the service: scale to zero, 1 GiB memory, startup CPU boost, startup probe on `/health/startup`, session affinity, concurrency 40. `DRY_RUN=1` prints the command. |
| `email-outbox.sh` | Infrastructure of the email outbox: Firestore indexes, Cloud Tasks queue, the invoker service account and its IAM, the environment variables, and the Brevo secrets. Subcommands: `indexes`, `tasks`, `sweep`, `status`, `brevo`. |
| `gemini-vertex-eu.sh` | Switches Gemini from AI Studio to Vertex AI on the `eu` multi-region. Subcommands: `stage`, `promote`, `rollback`. |
| `observability/apply.sh` | Log-based metrics, alert policies and the uptime check on `/health`: chat latency and failed turns, email dead-letters, edge origin, Cloud Run 5xx, content checks, App Check tokens, reCAPTCHA volume, changes of protection settings. `--dry-run` shows what it would do. |
| `../../infra/monitoring/setup_telemetry.ps1` | Agent token, tool and cost telemetry: BigQuery dataset (`syd_telemetry`), Cloud Logging sink (`syd-agent-telemetry-bq` for `chat_turn_timing`, `llm_call_timing` and `tool_call_timing`), deduplicated view `v_events_dedup`, 11 distribution metrics and the Cloud Monitoring dashboard (`infra/monitoring/syd-agents-dashboard.json`). |

> **Warning:** `gemini-vertex-eu.sh rollback` returns to the revision saved by
> `stage`. The AI Studio key was revoked on October 14, 2026, so a rollback to
> an AI Studio revision takes the whole chat down. Roll back to an earlier
> Vertex revision instead.

## Observability

`observability/` contains one YAML file per log-based metric and per alert
policy, and `apply.sh` applies them all:

```bash
NOTIFICATION_CHANNEL=projects/<project>/notificationChannels/<id> \
  bash backend_python/deploy/observability/apply.sh
```

Run it with `--dry-run` first: it reads the project and changes nothing. List the
channels with `gcloud beta monitoring channels list --format="value(name,displayName)"`.

Metrics and policies are created or updated on every run. An existing policy (same
display name) is replaced by its file and keeps its notification channels, so change
a policy in its file, not in the console. `NOTIFICATION_CHANNEL` goes only to the
policies that have no channel yet. The script stops before any change if a policy
would have no channel, if two policies have the same name or if a threshold is
missing. A new metric can take a minute to become visible to Monitoring, so the
script retries a policy a few times.

Some thresholds are not in the repo: `__NAME__` in a policy file is replaced by the
`NAME=<number>` line of `docs/security/soglie-avvisi.conf` (ignored by git; another
path with `THRESHOLDS_FILE`). `ENFORCED_SERVICES` in the same file lists the Firebase
services that require App Check: the two "Service checks" policies exist only for those.

The metrics read structured log lines from the `syd-brain` revisions:

- `Inner ADK run_async error captured` and `Outer ADKOrchestrator execution error.`, logged when an
  error cuts a chat turn short (usually a model ReadTimeout). The chat answers HTTP 200 anyway, so only `chat_turn_failed`
  sees it. Follow the conversation with `jsonPayload.session_ref` (a short hash of the session
  id; the id itself is never logged).
- `chat_turn_timing`, emitted for every chat turn (`src/core/chat_timing.py`).
- `email_dead_letter`, emitted once when an outbox email is abandoned after
  `EMAIL_MAX_ATTEMPTS` attempts or a permanent provider error
  (`src/services/email/outbox.py`). The alert fires within about five minutes
  and then stays open until 30 minutes pass without a new dead-letter, so later
  failures in that window don't send another email. The logs list all of them:
  filter on `jsonPayload.event="email_dead_letter"`.

- `model_armor_*`, one line per content check that failed, ran without a required filter,
  refused a content or was off (`src/services/model_armor/armor_events.py`), and one per chat
  turn answered without a completed check (`src/core/chat_timing.py`). Fields: `phase`,
  `error_class`, `reason`, always from a closed set.
- `app_check_invalid` and `app_check_keys_unavailable`, for a request token refused or not
  verifiable (`src/middleware/app_check.py`).

To test the dead-letter alert, either wait for a real dead-letter or force one
in a staging revision, for example with `EMAIL_MAX_ATTEMPTS=1` and an
unreachable SMTP host. Then check that the email arrives and that Logs
Explorer returns the line for the `syd-brain` service.

## Next steps

- Backend overview: [`../README.md`](../README.md)
- Manual maintenance scripts: [`../scripts/README.md`](../scripts/README.md)

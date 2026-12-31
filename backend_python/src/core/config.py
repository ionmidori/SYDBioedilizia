from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from src.core.media_policy import MAX_AUDIO_SIZE


class Settings(BaseSettings):
    """
    Centralized configuration for the application.
    Enforces strict typing and validation of environment variables.
    """
    ENV: str = Field(default="production", description="Environment: development, production. Defaults to production (fail-secure).")
    # 🔐 Auth bypass is DEV-ONLY and must be opted into EXPLICITLY (defence-in-depth).
    # A single ENV misconfiguration must NOT be enough to disable token verification:
    # the bypass requires BOTH ENV=development AND ALLOW_AUTH_BYPASS=True, and the
    # validator below hard-refuses startup if it is ever enabled outside development.
    ALLOW_AUTH_BYPASS: bool = Field(
        default=False,
        description="DEV ONLY. Skips Firebase token verification. Forbidden when ENV != development.",
    )
    # GOOGLE_CLOUD_PROJECT is the canonical GCP env var name.
    # PROJECT_ID is kept for backward compatibility with legacy code.
    GOOGLE_CLOUD_PROJECT: str = Field(
        default="",
        validation_alias=AliasChoices("GOOGLE_CLOUD_PROJECT", "PROJECT_ID", "GCP_PROJECT", "FIREBASE_PROJECT_ID"),
        description="GCP Project ID used by FirestoreSaver, Firestore, and Firebase Admin SDK.",
    )
    PROJECT_ID: str = Field(
        default="",
        description="Legacy alias — prefer GOOGLE_CLOUD_PROJECT for new code.",
    )

    # Secrets
    # We allow None during init if .env is missing, but logic should check them.
    # Ideally, we enforce them.
    GEMINI_API_KEY: str | None = Field(default=None, description="Required for Gemini AI models")
    GOOGLE_API_KEY: str | None = Field(default=None, description="Legacy alias for GEMINI_API_KEY")
    PINECONE_API_KEY: str | None = Field(default=None, description="Required for RAG Vector Database")

    # ── RAG retrieval tuning ──────────────────────────────────────────────────
    RAG_RERANK_ENABLED: bool = Field(
        default=False,
        description="Re-rank Pinecone candidates with a cross-encoder before returning. "
                    "Over-fetches RAG_RERANK_OVERFETCH×top_k, then keeps top_k by rerank score. "
                    "Default OFF: a retrieval eval (bge-reranker-v2-m3, 2026-06-28) showed no "
                    "unit-match@1 gain and a small @3 regression on the prezzario corpus. "
                    "Re-evaluate with Ragas / chunk-ID labels before enabling.",
    )
    RAG_RERANK_MODEL: str = Field(
        default="bge-reranker-v2-m3",
        description="Pinecone hosted reranker. bge-reranker-v2-m3 is multilingual (good for IT).",
    )
    RAG_RERANK_OVERFETCH: int = Field(
        default=4,
        description="Candidate multiplier for reranking: fetch top_k×this, rerank down to top_k.",
    )
    RAG_TIMEOUT_SECONDS: float = Field(
        default=8.0,
        description="Deadline for one Pinecone search inside a chat turn; on timeout the "
                    "search returns no results instead of stalling the reply.",
    )
    RAG_MIN_SCORE: float = Field(
        default=0.0,
        description="Drop results whose relevance score is below this threshold. "
                    "0.0 disables filtering. Tune against eval_rag.py (rerank scores run higher).",
    )
    PREZZARIO_FALLBACK_ENABLED: bool = Field(
        default=True,
        description="Price the works the price book lacks from the Prezzario Regionale Lazio 2023 "
                    "in the admin draft (src/services/prezzario_fallback.py). Off: they stay manual work.",
    )
    PREZZARIO_FALLBACK_MIN_SCORE: float = Field(
        default=0.85,
        description="Lowest similarity (multilingual-e5-large cosine, no rerank) of a prezzario article "
                    "used to price a work outside the price book; below it the work stays manual work "
                    "\"(da valutare)\". Tuned 4 Dec 2026 on 12 real works: every wrong match scored "
                    "<= 0.845 (paraschizzi, nicchia, parquet, mobile lavabo), the good ones 0.842-0.892. "
                    "Scores are packed (0.82-0.89): re-check after a re-ingestion of the prezzario.",
    )

    # ── Gemini model registry ────────────────────────────────────────────────
    # The ONLY place where Gemini model IDs live (see src/core/models.py). Every
    # agent, vision helper, tool and script resolves its model by ROLE from these
    # settings, so switching models is an env change (Cloud Run / .env), not a
    # code change. Pin GA model IDs; never floating aliases (`*-latest`).
    # A guard test fails if a "gemini-" literal appears anywhere else in src/.
    # Defaults (2026-10-10, product decision): 3.5 Flash-Lite for every chat role
    # (quotes included); 3.8 Flash ONLY to analyze the customer's uploaded photos
    # and videos (MODEL_VISION: vision helpers + any agent turn carrying media,
    # see src/adk/media_model_plugin.py). Validated with scripts/chat_latency_bench.py
    # + scripts/chat_quality_ab.py (blind LLM judge, 27 pairs): all-3.5-Flash-Lite
    # matched 3.8-Flash-for-quotes on quality (8-9, 10 ties) with a much shorter
    # latency tail, and both beat the retired gemini-3.1-flash-lite-preview.
    CHAT_MODEL_VERSION: str = Field(
        default="gemini-3.5-flash-lite",
        description="Fallback model for every text role whose MODEL_<ROLE> is unset.",
    )
    MODEL_ROUTER: str | None = Field(default=None, description="syd_orchestrator (router). Falls back to CHAT_MODEL_VERSION.")
    MODEL_TRIAGE: str | None = Field(default=None, description="triage sub-agent. Falls back to CHAT_MODEL_VERSION.")
    MODEL_DESIGN: str | None = Field(default=None, description="design sub-agent. Falls back to CHAT_MODEL_VERSION.")
    # Production overrides MODEL_QUOTE=gemini-3.8-flash (deploy/gemini-vertex-eu.sh, 2026-11-13):
    # multi_room_submit and room_correction evals require 3.8-flash to avoid premature registration/hallucinated amounts.
    MODEL_QUOTE: str | None = Field(default=None, description="quote sub-agent. Falls back to CHAT_MODEL_VERSION.")
    MODEL_VISION: str | None = Field(
        default="gemini-3.8-flash",
        description="Analysis of the customer's uploaded photos/videos: vision helpers (triage, video, "
                    "measurements, CAD) and every agent model call whose current user message carries "
                    "an image or video.",
    )
    MODEL_ARCHITECT: str | None = Field(
        default=None,
        description="Render prompt architect (architect.py). "
                    "Falls back to CHAT_MODEL_VERSION (gemini-3.5-flash-lite: 8.5x faster than "
                    "3.8-flash on 1024px JSON prompts, verified 2026-11-19 on Vertex EU).",
    )
    MODEL_INSIGHT: str | None = Field(default=None, description="Quote InsightEngine. Falls back to CHAT_MODEL_VERSION.")
    MODEL_SUMMARIZER: str | None = Field(
        default=None,
        description="History compaction and room brief updates, off the reply path. "
                    "Falls back to CHAT_MODEL_VERSION.",
    )
    MODEL_IMAGE: str = Field(
        default="gemini-3.1-flash-image-preview",
        description="Image generation / editing (renders).",
    )
    MODEL_TRANSCRIBE: str = Field(
        default="gemini-3.5-transcribe",
        description="Speech-to-text model for push-to-talk voice dictation in chat.",
    )
    TRANSCRIBE_LOCATION: Literal["eu", "global", "us"] = Field(
        default="eu",
        description="Vertex AI location for MODEL_TRANSCRIBE (eu keeps audio processing in the EU; "
                    "regional endpoints like europe-west1 do not serve Gemini 3.5 Transcribe).",
    )
    TRANSCRIBE_MAX_SECONDS: int = Field(
        default=60,
        ge=10,
        le=300,
        description="Maximum duration (seconds) of a single voice dictation recording.",
    )
    TRANSCRIBE_MAX_BYTES: int = Field(
        default=MAX_AUDIO_SIZE,
        ge=65536,
        le=15 * 1024 * 1024,
        description="Maximum upload payload size (bytes) for POST /api/transcribe.",
    )
    TRANSCRIBE_TIMEOUT_SECONDS: float = Field(
        default=30.0,
        gt=0,
        le=120.0,
        description="Per-attempt HTTP timeout (seconds) for Vertex AI transcription calls.",
    )
    TRANSCRIBE_RETRY_ATTEMPTS: int = Field(
        default=2,
        ge=1,
        le=5,
        description="Total attempts for transient Vertex AI transcription errors (1 = no retry).",
    )
    # Per-role thinking level: minimal | low | medium | high. Unset = model default.
    THINKING_LEVEL_ROUTER: str | None = Field(default="minimal")
    THINKING_LEVEL_TRIAGE: str | None = Field(default="minimal")
    THINKING_LEVEL_DESIGN: str | None = Field(default="minimal")
    THINKING_LEVEL_QUOTE: str | None = Field(default="low")
    THINKING_LEVEL_VISION: str | None = Field(default="low")  # 3.8 Flash has no "minimal"
    THINKING_LEVEL_ARCHITECT: str | None = Field(default="low")
    THINKING_LEVEL_INSIGHT: str | None = Field(default=None)
    # The InsightEngine call of the quote, bounded: on 30 Nov 2026 two analyses waited
    # 78-80 s on Vertex `global` (usually 2-10 s). A timed-out call is tried again.
    INSIGHT_TIMEOUT_SECONDS: float | None = Field(
        default=25.0, gt=0, description="Per-attempt timeout of the InsightEngine call (None: no limit)."
    )
    INSIGHT_RETRY_ATTEMPTS: int = Field(
        default=2, ge=1, description="Total attempts of the InsightEngine call when one times out."
    )
    THINKING_LEVEL_SUMMARIZER: str | None = Field(default="low")
    # The quick check "does this message change the quote?" before a new analysis
    # (src/services/quote_change_check.py): fast model, minimal thinking, short timeout.
    MODEL_CHANGE_CHECK: str | None = Field(
        default=None, description="Quote change check. Falls back to CHAT_MODEL_VERSION."
    )
    THINKING_LEVEL_CHANGE_CHECK: str | None = Field(default="minimal")
    QUOTE_CHANGE_CHECK_TIMEOUT_SECONDS: float = Field(default=8.0, gt=0)
    # Which rooms a message without a room talks about (src/services/quote_room_scope.py):
    # fast model, minimal thinking, short timeout.
    MODEL_ROOM_SCOPE: str | None = Field(
        default=None, description="Room scope check of the quote. Falls back to CHAT_MODEL_VERSION."
    )
    THINKING_LEVEL_ROOM_SCOPE: str | None = Field(default="minimal")
    QUOTE_ROOM_SCOPE_TIMEOUT_SECONDS: float = Field(default=8.0, gt=0)
    # Per-call limits for the chat agents. Unset = SDK defaults (no timeout, no retry).
    LLM_TIMEOUT_SECONDS: float | None = Field(
        default=30.0,
        description="Per model-call HTTP timeout for chat agents. Production calls of the retired "
                    "preview model reached 35-45s; a bounded call + retry beats an unbounded tail.",
    )
    LLM_RETRY_ATTEMPTS: int | None = Field(
        default=2, description="Total attempts per model call (1 = no retry) for chat agents."
    )
    # Production logs 16-30 Nov 2026: the quote model sometimes stays silent until the
    # timeout and the retry answers in 2-18 s; a turn failed only when two attempts in a
    # row stalled. A third attempt for the quote agent only. It does not follow
    # LLM_RETRY_ATTEMPTS: to stop every retry set both to 1 (None, from code only, falls back).
    LLM_RETRY_ATTEMPTS_QUOTE: int | None = Field(
        default=3, ge=1, description="Total attempts per model call for the quote agent."
    )
    # Production logs 2 Dec 2026: gemini-4-hydrogen answered in 10.7 s (median) to 18 s and,
    # with the 20 s chat timeout, every attempt of a turn could time out (one client lost 4
    # turns in a row; successful calls reached 22.5 s on 30 Nov). The quote agent gets its own,
    # longer timeout; the other chat agents (flash-lite, ~1 s) keep LLM_TIMEOUT_SECONDS.
    # Budget: timeout x LLM_RETRY_ATTEMPTS_QUOTE (30 s x 3 ~ 92 s with backoff) must stay well
    # under the 180 s turn limit (adk_orchestrator.py, asyncio.timeout(180)), and short enough
    # that a stalled call is retried soon. It always wins over LLM_TIMEOUT_SECONDS for the
    # quote agent (None falls back, from code only).
    LLM_TIMEOUT_SECONDS_QUOTE: float | None = Field(
        default=30.0, gt=0, description="Per model-call HTTP timeout for the quote agent."
    )
    # Thinking counts against it. Chat calls stayed under 1,300 tokens in 30 days of
    # production logs (Dec 2026): the cap only stops a model that runs away. A cut
    # answer is logged as `llm_output_truncated`.
    LLM_MAX_OUTPUT_TOKENS: int | None = Field(
        default=8192, description="Max output tokens for chat agents."
    )
    # Gemini backend: AI Studio (API key) by default, Vertex AI when true. The
    # google-genai client (and ADK) read the same env vars directly.
    GOOGLE_GENAI_USE_VERTEXAI: bool = Field(default=False)
    GOOGLE_CLOUD_LOCATION: str = Field(
        default="global",
        description="Vertex AI location for Gemini. `global` = no regional processing guarantee, but the only "
                    "endpoint where gemini-3.8-flash answers in a few seconds (on `eu` it took 38-49 s, "
                    "verified 2026-11-20). `eu` keeps data in the EU; europe-west1 does not serve Gemini 3.x.",
    )
    MODEL_VALIDATION_STRICT: bool = Field(
        default=False,
        description="Fail startup when a configured model ID is unknown to the API (staging).",
    )
    MODEL_VALIDATION_TIMEOUT_SECONDS: float = Field(
        default=10.0,
        description="HTTP timeout of each model lookup in the startup validation (the shared "
                    "genai client has none: an unanswered lookup hung syd-brain-00692).",
    )
    # The startup probe (deploy/cloud-run-config.sh) must outlast the imports plus
    # one limit per warm-up round (parallel steps, then each sequential step):
    # tests/unit/test_startup_probe_budget.py checks it.
    WARMUP_STEP_TIMEOUT_SECONDS: float = Field(
        default=20.0,
        description="Time limit of each startup warm-up step; past it the instance becomes "
                    "ready without that step (src/core/warmup.py).",
    )

    # ── ADK chat context (Phase 138 PR-5, tuned P0.5 F-10) ──────────────────
    # History compaction (src/adk/compaction.py): once a model call's prompt
    # reaches the threshold, the older events of the session become one summary
    # organized by room; the newest events stay verbatim. The quote agent's base
    # prompt + tools is ~15.5k tokens, so 28000 compacts only once history adds
    # ~12k tokens instead of thrashing implicit prefix cache every turn.
    ADK_COMPACTION_TOKEN_THRESHOLD: int = Field(
        default=28000, gt=0, description="Prompt tokens of the last model call that trigger a compaction."
    )
    ADK_COMPACTION_EVENT_RETENTION: int = Field(
        default=12, ge=0, description="Newest session events kept verbatim by a compaction."
    )
    ADK_SUMMARIZER_TIMEOUT_SECONDS: float = Field(
        default=30.0, gt=0, description="Deadline of one compaction summary; past it the history stays as is."
    )
    # Explicit Gemini context cache (src/adk/app_factory.py). Off: on Vertex `eu`
    # cache creation took 0.9-117 s (2026-10-28) and ADK creates it before the
    # model call, on the first-token path. The static prompts already form a
    # stable prefix for Gemini's implicit cache.
    ADK_CONTEXT_CACHE_ENABLED: bool = Field(default=False)
    ADK_CONTEXT_CACHE_MIN_TOKENS: int = Field(
        default=4096, ge=0, description="Previous prompt tokens needed to create a cache (Gemini 3 floor: 4096)."
    )
    ADK_CONTEXT_CACHE_TTL_SECONDS: int = Field(default=900, gt=0)
    ADK_CONTEXT_CACHE_INTERVALS: int = Field(
        default=10, ge=1, le=100, description="Invocations served by one cache before it is refreshed."
    )
    ADK_CONTEXT_CACHE_CREATE_TIMEOUT_MS: int = Field(
        default=1500, gt=0, description="Cache creation deadline; past it the call goes out uncached."
    )
    # Room brief (scheda stanza) refreshed in the background after a turn (src/services/room_brief.py).
    ROOM_BRIEF_ENABLED: bool = Field(default=True)
    ROOM_BRIEF_TIMEOUT_SECONDS: float = Field(default=45.0, gt=0)
    ROOM_BRIEF_HISTORY_MESSAGES: int = Field(
        default=20, ge=1, description="Newest messages of the room read by one refresh."
    )
    # Client chat shown in the admin dossier (src/services/admin_chat.py).
    ADMIN_CHAT_MAX_MESSAGES: int = Field(
        default=200, ge=1, le=1000, description="Newest chat rows read for the admin dossier."
    )

    # Feature Flags (App Check enabled by default for production safety)
    ENABLE_APP_CHECK: bool = Field(default=True, description="Enable Firebase App Check (set to false for local dev)")
    APP_CHECK_ALLOWED_APP_IDS: list[str] = Field(
        default=[],
        description="Firebase app IDs whose App Check tokens are accepted, as a JSON list "
                    '(["1:123:web:abc"]). Empty: any app of the project.',
    )
    APP_CHECK_FALLBACK_ADMIN_MAX_AUTH_AGE_SECONDS: int = Field(
        default=900, ge=60, le=86400,
        description="Admin routes without an App Check token (iPhone: reCAPTCHA failing) need a "
                    "sign-in at most this old (step-up, Firebase 'recent sign-in required').",
    )
    ERASURE_MAX_AUTH_AGE_SECONDS: int = Field(
        default=900, ge=60, le=3600,
        description="DELETE /api/users/me (irreversible) and the registration of a passkey need a "
                    "sign-in at most this old, with or without App Check (step-up, SYD-SEC-05). Separate from the admin window: "
                    "relaxing that one for iPhone admins must not weaken the erasure.",
    )
    APP_CHECK_FALLBACK_CHAT_EXTRA_COST: int = Field(
        default=2, ge=0, le=29,
        description="Extra hits per chat turn of a signed-in user without App Check: with the "
                    "30/minute limit, 2 gives 10 turns a minute (a third of the attested rate).",
    )
    # P1 Requirement: EU Region constraint for ADK
    ADK_LOCATION: str = Field(
        default="europe-west1",
        description="GCP Region for Vertex AI ADK to enforce GDPR Data Residency"
    )
    # P1 Requirement: CMEK Encryption
    ADK_CMEK_KEY_NAME: str | None = Field(
        default=None,
        description="Cloud KMS Key Name for CMEK encryption of ADK Sessions"
    )

    # Auth & Infrastructure
    RP_ID: str | None = Field(default=None, description="WebAuthn Relying Party ID")
    FIREBASE_CREDENTIALS: str | None = Field(default=None, description="Path to firebase credentials json")

    # Firebase Environment Variables (Alternative to JSON file)
    FIREBASE_PROJECT_ID: str | None = None
    FIREBASE_PRIVATE_KEY_ID: str | None = None
    FIREBASE_PRIVATE_KEY: str | None = None
    FIREBASE_CLIENT_EMAIL: str | None = None
    FIREBASE_CLIENT_ID: str | None = None
    FIREBASE_STORAGE_BUCKET: str | None = None

    ADMIN_DASHBOARD_URL: str = Field(
        default="http://localhost:3000/admin/quotes",
        description="Base URL of the admin console quote inbox (/admin/quotes); a quote dossier is {url}/{project_id}.",
    )

    # Account Lifecycle (GDPR B2C Inactivity Policy)
    LIFECYCLE_SECRET: str | None = Field(
        default=None,
        description="Shared secret for POST /internal/lifecycle/run (X-Lifecycle-Secret header). Set in Cloud Scheduler job.",
    )
    LIFECYCLE_WARN_MONTHS: int = Field(default=12, description="Months of inactivity before warning email is sent.")
    LIFECYCLE_DISABLE_MONTHS: int = Field(default=13, description="Months of inactivity before Firebase Auth is disabled.")
    LIFECYCLE_ANONYMIZE_MONTHS: int = Field(default=24, description="Months of inactivity before Firestore PII is anonymized.")
    RETENTION_ORPHAN_PURGE_ENABLED: bool = Field(
        default=False,
        description=(
            "Let the retention phase erase orphaned remains (projects whose session no longer "
            "exists). Off: they are only counted (shown in /admin). Expired guest sessions, "
            "projects binned > 30 days and expired legal holds are always erased."
        ),
    )

    # Room measurement from the client photo (quote InsightEngine input).
    # Observed 40–143 s in production with code execution, removed since; the tool is
    # best-effort (defaults are used without it), so cap the tail latency.
    MEASURE_ROOM_TIMEOUT_SECONDS: float = Field(default=60.0, gt=0)
    # How long the quote waits for a new measurement before going on without it
    # (it ends in the background, cached for the next draft). Waiting the whole
    # timeout made a quote turn 118 s long, ~100 s of it silent (9 Dec 2026).
    QUOTE_MEASURE_WAIT_SECONDS: float = Field(default=10.0, gt=0)
    # Photos of a room measured when one is filed or the client picks it (services/room_photo_vision.py)
    ROOM_VISION_ENABLED: bool = Field(default=True)
    ROOM_VISION_MAX_PHOTOS: int = Field(
        default=3, ge=1, description="Photos read per room: the reference one and the others compared with it."
    )
    PHOTO_DIFF_TIMEOUT_SECONDS: float = Field(default=45.0, gt=0)

    # Admin area (/admin): role=admin custom claim, optionally with a second factor
    ADMIN_REQUIRE_MFA: bool = Field(
        default=False,
        description="Require firebase.sign_in_second_factor in admin ID tokens "
                    "(enable after admins enrolled Identity Platform TOTP).",
    )

    # Model Armor (Runtime Guardrails — OWASP LLM01/LLM02)
    MODEL_ARMOR_ENABLED: bool = Field(
        default=True,
        description="Enable Model Armor API guardrails (OWASP LLM01/LLM02). "
                    "Secure-by-default: inert until MODEL_ARMOR_TEMPLATE_ID is also set "
                    "(get_model_armor_service() returns None and guardrails no-op), so "
                    "enabling this has no effect until a template is configured in GCP.",
    )
    MODEL_ARMOR_TEMPLATE_ID: str = Field(
        default="",
        description="Model Armor template ID from GCP console (defines active filters).",
    )
    MODEL_ARMOR_LOCATION: str = Field(
        default="us-central1",
        description="Regional endpoint for Model Armor API.",
    )
    OUTPUT_GUARDRAIL_STREAMING: bool = Field(
        default=True,
        description="True (stream-then-verify): reply text is streamed as it is generated and "
                    "the output guardrails (leak filter on the accumulated text, Model Armor on "
                    "the final response) retract it with a `data-redact` part if they block it — "
                    "blocked text can be visible for the time it takes to finish the reply. "
                    "False (verify-then-stream): text is held until Model Armor approved the final "
                    "response, then sent at once — nothing unscanned is ever shown, but the user "
                    "waits for the whole reply (no token streaming of text).",
    )
    AUTH_TOKEN_CACHE_SECONDS: float = Field(
        default=0.0,
        description="OFF by default (strict revocation): every request checks revocation with "
                    "Firebase Auth. When > 0, a verified ID token (by hash) is reused for this "
                    "long, capped at its expiry, saving that round trip — but a token revoked "
                    "server-side stays usable for up to this window on an instance.",
    )
    MODEL_ARMOR_TIMEOUT_SECONDS: float = Field(
        default=5.0,
        description="Overall deadline for one Model Armor scan, transient-error retries "
                    "included (scans take 0.1-0.8s). Past it the verdict follows "
                    "MODEL_ARMOR_FAIL_CLOSED, like any other Model Armor error.",
    )
    MODEL_ARMOR_DOCUMENT_TIMEOUT_SECONDS: float = Field(
        default=15.0,
        description="Deadline for the Model Armor scan of an uploaded PDF (SYD-SEC-08), retries "
                    "included. Past it the upload follows MODEL_ARMOR_FAIL_CLOSED.",
    )
    MODEL_ARMOR_FAIL_CLOSED: bool = Field(
        default=False,
        description="F-02: when True, a Model Armor API error/timeout BLOCKS the "
                    "prompt/response (fail-closed) instead of passing it through "
                    "(fail-open). Note: this only affects requests where Model Armor "
                    "is active — it has no effect if MODEL_ARMOR_TEMPLATE_ID is unset.",
    )

    EDGE_PROXY_SECRET: SecretStr | None = Field(
        default=None,
        description="SYD-SEC-06: secret Vercel sends in X-SYD-Edge-Secret. With it the first "
                    "X-Forwarded-For value (set by Vercel) is the client IP; without it the "
                    "last one (appended by Google's front end) is. Unset: first value, as "
                    "before (src/core/client_ip.py). Set it on Vercel first, then here.",
    )
    EDGE_PROXY_SECRET_PREVIOUS: SecretStr | None = Field(
        default=None,
        description="SYD-SEC-06 rotation: the old edge secret, still accepted while Vercel "
                    "moves to the new EDGE_PROXY_SECRET. Remove it once Vercel has the new one.",
    )
    ENFORCE_EDGE_SECRET: bool = Field(
        default=False,
        description="PR-1 Origin Protection: when True, EdgeOriginMiddleware rejects direct "
                    "HTTP requests to Cloud Run lacking a valid X-SYD-Edge-Secret header "
                    "(except health/startup probes and machine-to-machine internal/webhook routes). "
                    "Keep False until Vercel sends the header on every SSR and API path.",
    )

    # Native email (SMTP provider for the transactional outbox, src/services/email/)
    SMTP_HOST: str | None = Field(default=None, description="SMTP server hostname (e.g. smtp.gmail.com)")
    SMTP_PORT: int = Field(default=587, description="SMTP server port (587 for STARTTLS, 465 for SSL)")
    SMTP_USER: str | None = Field(default=None, description="SMTP username/email for authentication")
    SMTP_PASSWORD: str | None = Field(default=None, description="SMTP password or app-specific password")
    SMTP_FROM_EMAIL: str = Field(default="noreply@sydbioedilizia.com", description="Sender email address for notifications")
    SMTP_FROM_NAME: str = Field(default="SYD Bioedilizia", description="Sender display name for notifications (e.g. 'SYD Bioedilizia <noreply@...>')")
    ADMIN_EMAIL: str | None = Field(default=None, description="Admin email address for quote review notifications")

    # Transactional email platform (Phase 128 — Fase 4): outbox + provider.
    EMAIL_PROVIDER: Literal["smtp", "brevo", "console"] = Field(
        default="smtp", description="smtp (Gmail today) | brevo (EU, needs a verified domain) | console (dev/tests)"
    )
    EMAIL_FROM_ADDRESS: str | None = Field(default=None, description="Sender address; falls back to SMTP_FROM_EMAIL")
    EMAIL_FROM_NAME: str | None = Field(default=None, description="Sender name; falls back to SMTP_FROM_NAME")
    EMAIL_REPLY_TO: str | None = Field(default=None, description="Reply-To; falls back to the sender address")
    EMAIL_MAX_ATTEMPTS: int = Field(default=5, ge=1, le=10, description="Send attempts before dead-lettering")
    BREVO_API_KEY: str | None = Field(default=None, description="Brevo transactional API key (Secret Manager)")
    BREVO_WEBHOOK_TOKEN: str | None = Field(
        default=None, description="Bearer token Brevo sends on webhook calls (Secret Manager, >=32 chars)"
    )
    # Internal email endpoints (/internal/email/dispatch/{id}, /internal/email/sweep)
    # are called by Cloud Tasks with an OIDC token of a dedicated service account.
    EMAIL_INTERNAL_BASE_URL: str | None = Field(
        default=None, description="Public base URL of this service, used to build the Cloud Tasks targets"
    )
    EMAIL_INTERNAL_AUDIENCE: str | None = Field(
        default=None, description="OIDC audience accepted on the internal email endpoints"
    )
    EMAIL_INTERNAL_INVOKER_EMAIL: str | None = Field(
        default=None, description="Service account whose OIDC tokens the internal email endpoints accept"
    )
    # Event-driven retries (no recurring job): a task only when an email is queued or failed.
    EMAIL_TASKS_QUEUE: str | None = Field(default=None, description="Cloud Tasks queue name (None = disabled)")
    EMAIL_TASKS_LOCATION: str = Field(default="europe-west1", description="Cloud Tasks queue location")

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",  # Allow extra keys in .env
        populate_by_name=True,  # Allow field name OR alias for setting values
    )

    @model_validator(mode="after")
    def _sync_project_id(self) -> "Settings":
        """Keep PROJECT_ID in sync with GOOGLE_CLOUD_PROJECT for legacy code."""
        if not self.PROJECT_ID:
            self.PROJECT_ID = self.GOOGLE_CLOUD_PROJECT
        return self

    @model_validator(mode="after")
    def _forbid_auth_bypass_in_prod(self) -> "Settings":
        """Fail-secure: refuse to start if the auth bypass is enabled outside development.

        This guarantees a single env-var slip (e.g. ALLOW_AUTH_BYPASS leaking into a
        production deployment) can never silently disable Firebase token verification.
        """
        if self.ENV != "development" and self.ALLOW_AUTH_BYPASS:
            raise ValueError(
                "ALLOW_AUTH_BYPASS must not be True when ENV != 'development' "
                f"(ENV={self.ENV!r}). Refusing to start with auth verification disabled."
            )
        return self

    @model_validator(mode="after")
    def _require_edge_secret_when_enforced(self) -> "Settings":
        """Fail-closed: refuse to start when origin enforcement is enabled without a secret.

        On Cloud Run a revision that fails startup keeps 100% of traffic on the
        previous healthy revision instead of rejecting every site visitor.
        """
        if self.ENFORCE_EDGE_SECRET:
            raw = (
                self.EDGE_PROXY_SECRET.get_secret_value().strip()
                if self.EDGE_PROXY_SECRET is not None
                else ""
            )
            if not raw:
                raise ValueError(
                    "ENFORCE_EDGE_SECRET is True but EDGE_PROXY_SECRET is unset or blank. "
                    "Configure EDGE_PROXY_SECRET before enabling origin enforcement."
                )
        return self

    @model_validator(mode="after")
    def _warn_weak_secrets_in_prod(self) -> "Settings":
        """F-07: warn (non-blocking) if production security secrets look weak.

        Non-fatal on purpose — optional integrations (lifecycle scheduler, Brevo
        webhook) may legitimately be unconfigured. Rotate any set secret to >=32 random
        chars and prefer a secret manager over committed/.env values in prod.
        """
        if self.ENV == "production":
            import logging
            _log = logging.getLogger(__name__)
            for name in ("LIFECYCLE_SECRET", "BREVO_WEBHOOK_TOKEN", "EDGE_PROXY_SECRET"):
                value = getattr(self, name, None)
                text = value.get_secret_value().strip() if isinstance(value, SecretStr) else value
                if text and len(text) < 32:
                    _log.warning(
                        "[config] %s is set but short (<32 chars) in production — "
                        "rotate to a high-entropy secret (>=32 chars).",
                        name,
                    )
        return self

    @property
    def email_from_address(self) -> str:
        return self.EMAIL_FROM_ADDRESS or self.SMTP_FROM_EMAIL

    @property
    def email_from_name(self) -> str:
        return self.EMAIL_FROM_NAME or self.SMTP_FROM_NAME

    @property
    def email_reply_to(self) -> str:
        return self.EMAIL_REPLY_TO or self.email_from_address

    @property
    def api_key(self) -> str:
        """Unified accessor for Gemini API Key."""
        key = self.GEMINI_API_KEY or self.GOOGLE_API_KEY
        if not key:
            raise ValueError("GEMINI_API_KEY or GOOGLE_API_KEY is missing in environment variables.")
        return key

# Singleton instance
settings = Settings()

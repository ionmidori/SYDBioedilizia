---
paths:
  - "backend_python/**/*.py"
---

# Backend Architecture (Python/FastAPI)

## 3-Tier Flow (CRITICAL)
Frontend -> Backend -> ADK Orchestrator is the flow for all business logic and every AI call: never bypass tiers. Two exceptions, both under the Firebase rules: read-only `onSnapshot` on the user's own Firestore data, and file uploads/downloads through Firebase Storage. The client never writes to Firestore.

## Key Entry Points
- `main.py` -> `/chat/stream` streaming endpoint (token streaming; per-turn latency logged as `chat_turn_timing`, see `src/core/chat_timing.py`). `to_ui_message_stream` (`src/utils/stream_protocol.py`) reads the turn in a task of its own and sends an SSE comment (`: keep-alive`, ignored by the AI SDK parser) after every 15 s without a chunk: Safari on iPhone dropped a quote turn silent for ~100 s ("Load failed", 9 Dec 2026). After 3 s without a chunk and with no tool running it also sends one status "Ci sto ancora lavorando…" per wait (`src/utils/stream_waiting.py`). Each model call is logged as `llm_call_timing` with `status` (`ok`, `error`, `unfinished`, `not_sent`) and `attempts`: the SDK repeats refused requests by itself, an httpx hook set in `build_adk_model` counts them
- Gemini model IDs: ONLY in `src/core/config.py`, resolved by role via `src/core/models.py` (a guard test fails on any `"gemini-` literal elsewhere)
- `src/adk/adk_orchestrator.py` wraps `google.adk.runners.Runner`
- `src/adk/agents.py` — triage / design / quote sub-agents + syd_orchestrator router
- `src/adk/tools.py` — 13 FunctionTools (no price tool: the client never gets figures, 3 Dec 2026) (room tools `select_room` / `assign_media_to_room` / `rename_room` / `get_room_context`, Phase 138); session-scoped tools take `session_id` and trust it only via `_trusted_session_id`. No tool may call an external automation endpoint (n8n removed: quote emails go through the outbox, `src/services/email/outbox.py`). A quote is sent only by the "Invia richiesta" button (`POST /api/quote/{id}/submit`, `src/services/quote_submission.py`): the agent registers it with `suggest_quote_items` and never sends it (card-recap flow, 27 Nov); no quote batches (removed in Phase 138 PR-4)
- `src/adk/session.py` — InMemorySessionService (ephemeral; history injected from Firestore on restart, with the room index, the active room's brief and `[Foto id · Stanza]` labels)
- `src/adk/app_factory.py` — the one ADK App (plugins, history compaction, optional explicit context cache), shared by the orchestrator and the multi-room evals; history compaction only after a turn (`PostTurnCompactionPlugin` turns off ADK's compaction before each model call, which would delay the first token and could summarize away the current user message) and `SydRunner` runs it in the background (`src/adk/compaction.py`, summary organized by room)
- `src/adk/session_context.py` — agents' prompts are `static_instruction` (stable prefix for Gemini's cache); the "CONTESTO SESSIONE" block is their `instruction`, sent by ADK as the last content before the user turn. Guardrails and plugins read the turn's message from `callback_context.user_content`, never "the last user content". The router's block ends with "INSTRADAMENTO DEL PREVENTIVO" when the client asks to prepare or change the quote naming it (`quote_step.routes_to_quote`: the words, never the step, which is too wide to move a turn), unless a sub-agent already gave this turn back (`quote_gate.orchestrator_instruction`, no loop): the router never answers a quote change itself. Each sub-agent's prompt ends with `handoff_protocol` (`src/prompts/components/handoff.py`): outside its task, or needing a tool it lacks, it gives the turn back with `transfer_to_agent(agent_name="syd_orchestrator")` and never claims an action it did not do with its own tool; sub-agents have `disallow_transfer_to_peers=True` (only the router decides who works)
- `src/services/room_brief.py` — room brief (scheda stanza) refreshed in the background after a turn with new facts (`ModelRole.SUMMARIZER`); never on the reply path
- `src/services/room_photo_vision.py` — when `assign_media_to_room` files a photo in a room or `select_room` makes it active, its reference photo is measured and each other photo compared with it (one call each), in the background; stored as `RoomSchema.photo_estimate` (backend-only: with the spec in `private_data/room_{room_id}`, only through `src/repositories/room_private.py`), reused by the quote for the same photo and shown in the brief as "stima da foto". The quote waits for a new photo measurement at most `QUOTE_MEASURE_WAIT_SECONDS` (10 s; the measurement takes 40–143 s): then it goes on with what is already known of the room's other photos (stored estimate or cache, no model call, 3 s at most; never in a chat without rooms), else the defaults, and the measurement ends in the background, cached for the next draft. Quote and room estimate both measure through `measure_photo_once` (`src/services/photo_measurement.py`): one call per photo (hash of the bytes) at a time, and a pause after a failure: 10 minutes for a timeout or an unusable reply, 1 minute for a network, 429 or 5xx error
- `src/services/quote_proposal.py` — when the team has the quote ("relay"), `suggest_quote_items` still analyses the change (specs not saved, quote not written) and `quote_followup.stage_proposal` keeps it waiting for the client (`private_data/quote_proposal_pending`, replaced per request, no email: decision of 2 Dec 2026); the card shows the button (`ConfirmationState.proposal_pending`) and `POST /api/quote/{id}/proposal/submit` (`send_pending_proposal`) moves it to `private_data/quote_proposal` with the request and the admin email in one transaction (409 and dropped if the quote left "relay" meanwhile; `clear_chat` drops a waiting change too, on a room clear only if it changes that room's works: `drop_pending_proposal`); the email carries its range, the dossier returns it (`QuoteDossier.proposal`). The admin hears of a change ONLY with its proposal and only after the client's click: no work for room sections already priced gets "già nel preventivo" in the chat, unless the client asks a removal (`reply_reading.asks_removal`: the proposal/draft drops those sections); next to works for other rooms, a priced room analysed without works stays as it is and leaves only when the client's words remove that room (`reply_reading.names_taken_out`, strict: in doubt it stays; `build_draft_keeping(removed_room_ids=…)`); a priced room analysed with new works keeps its quoted ones and the lines the team edited (`services/quoted_works.py`): one leaves only when the analysis names it in `InsightAnalysis.dropped_works`, a removal it does not name is asked; the quote is the truth, not the stored spec (a stored package is kept as such only while the quote has exactly its lines, the rest stays line by line as `KeptItem`); every quoted work that goes down or away is a check for the team (`reduced_works`); a cleared room keeps its works only in a quote with the team; a missing detail is asked first; a failed analysis asks to retry; an SKU the price book lacks becomes a manual work "(da valutare)", never a refusal; a proposal that only drops lines (`quote_diff.only_drops`: lines by room/SKU/qty to the cent, manual works; an identical one is still relayed, a finish may have changed) with no removal asked is the model's slip, not staged (both relay paths). Before the analysis, when a quote exists, `quote_change_check.asks_quote_change` (role `CHANGE_CHECK`, flash-lite, 8 s, fail-open) returns `QuoteChange`: `change` → analysis, `no_change` → "già nel preventivo", `unclear` → `_which_change_reply` asks what to change; neither of the last two analyses or stages, except when messages no quote call read yet (acknowledgements aside) are about a room that neither the quote prices nor a prepared change holds, or the latest one answers what the last call asked about such a room (`_new_room_asked`: the analysis runs) (removals skip it; tests stub it in `tests/conftest.py`). Works always go to rooms (30 Nov 2026): before the analysis `quote_room_scope.classify_room_scope` (role `ROOM_SCOPE`, flash-lite, 8 s) reads the client messages sent without a room: rooms (a place named but not a room, e.g. corridoio, is created with `room_tools.select_room`), whole home (every room, asked once which other rooms), info, unclear (asked "in quale stanza"; a failed check asks about the messages after the last quote call). The "Generale" section is no longer analysed in a home with rooms: it holds only the site costs `room_aggregation` moves there; its stored lines are carried over. The house quote line of the session block lists the priced rooms (`sezioni:`): the quote prompt rule SEZIONI (repeated in the step lines when a quote exists) asks first when a priced room is named without saying what to change. The InsightEngine call is bounded (`INSIGHT_TIMEOUT_SECONDS`, `INSIGHT_RETRY_ATTEMPTS`, tried again on a timeout)

## Middleware Stack (outermost → innermost)
Registered in ONE block in `main.py` ("Middleware stack"); `add_middleware()` is LIFO.
1. `RequestIDMiddleware` — X-Request-ID on every response (errors included)
2. `SecurityHeadersMiddleware` (`middleware/security_headers.py`)
3. `CORSMiddleware` — outside App Check/catcher, so their 403/500 carry `Access-Control-Allow-Origin` (#482)
4. `GlobalErrorCatcherMiddleware` — JSON envelope for anything that escapes
5. `AppCheckMiddleware` (`middleware/app_check.py`)
6. `IdempotencyMiddleware` (`middleware/idempotency.py`)
7. `MetricsMiddleware` (`middleware/metrics.py`)
All raw ASGI (never `BaseHTTPMiddleware`: it buffers `/chat/stream`). Order guarded by
`tests/unit/test_middleware_order.py`; error contract by `test_api_error_contract.py`.

## Code Conventions
- **Pydantic V2**: Use `model_config`, `Field(alias=...)`, `model_dump()`
- **Logging**: Use structured logger from `core/logger.py` (auto-injects request ID)
- **Errors**: raise `AppException` (from `core/exceptions.py`) with an error code in new code, and always when the client must recognise the error. Existing `HTTPException`s can stay: convert them only when you already change that route
- **Async**: Prefer `async def` for I/O. Wrap sync Firebase SDK calls in `run_in_threadpool()` or `asyncio.to_thread()`
- **Imports** at module top-level, except to break a circular import or defer a heavy library: say which in a comment
- **BLE001 ratchet**: never add a new `# noqa: BLE001`; narrow existing ones when touching a module (canonical policy: `pyproject.toml`, ruff section)
- **Brand (quote emails, PDF)**: colours only as semantic roles through `src/core/brand.py` (`BRAND.color("<role>")`), generated from `web_client/brand` by `npm run brand:build` into `src/brand/`; never a hex or a ReportLab named colour (guard: `tests/unit/test_brand.py`)
- **Money**: amounts are `Decimal` through `src/core/money.py` (`Money` field type, `line_total` / `compute_totals` / `sum_amounts` / `to_cents`, ROUND_HALF_UP to the cent) and stay JSON numbers in Firestore and the API. Never `round(…, 2)` or float arithmetic on an amount (guard: `tests/unit/test_money_guard.py`). Same rule as `web_client/lib/money.ts`, pinned by `contracts/money/golden_vectors.json` (regenerate with `scripts/generate_money_vectors.py`)

## Firebase Schema ("Golden Sync")
MUST maintain 1:1 parity between Pydantic (Python) and TypeScript interfaces.
- Check it with `npm run contract:diff`: builds the OpenAPI spec in-process (`app.openapi()`, no server, no model call) and reports fields and enum values that differ from `web_client/types` (zod schemas included); `--strict` adds required/optional/null mismatches. Report-only, nothing is generated. Schema/type pairs with different names: `contracts/openapi-ts-aliases.json`
- `users/{uid}`, `projects/{projectId}`, `sessions/{sessionId}/messages`, `leads/{leadId}`
- Row-level security on `userId` field (all writes require auth)

## Testing (Pytest)
- `asyncio_mode = "auto"` in pyproject.toml
- Use `pytest-mock` for Firebase Admin SDK, Vertex AI calls
- Markers: `integration` for live API tests
- ALWAYS mock in `jest.setup.js` for frontend tests — JSDOM cannot run real Firebase SDK

## Dependencies (uv — read before touching pyproject.toml)
- `backend_python` is **uv-managed**: `pyproject.toml` declares floors, `uv.lock` is
  what the Docker image installs. **A floor bump without a re-lock ships nothing.**
- Always `uv lock` after editing `pyproject.toml`, and commit `uv.lock` in the same PR.
  CI enforces this (`uv lock --check` in `backend-tests.yml`).
- `--locked` ≠ `--frozen`. `--frozen` only means "do not update the lock" and accepts a
  stale one **silently**; `--locked` asserts lock/pyproject are in sync and fails otherwise.
  Use `--locked` everywhere (Dockerfile, CI) — see PR #291 for the incident this prevents.
- Dependabot must use `package-ecosystem: "uv"` for this directory, never `"pip"`
  (`pip` rewrites only the floors and leaves `uv.lock` untouched).

## Security
- JWT via `src/auth/jwt_handler.py`
- Firebase App Check on all routes except `/health` and the public paths. A MISSING token (iPhone: reCAPTCHA low scores / timeouts) is placed in a trust tier by the ID token (`middleware/app_check.py`, constants in `core/trust_tiers.py`): strong account (verified email + linked Google/Apple identity, even when signed in by passkey) → every route, chat at 1/3 rate (`charge_unattested`); admin powers (`auth/admin.py`) only with a sign-in ≤ `APP_CHECK_FALLBACK_ADMIN_MAX_AUTH_AGE_SECONDS` (403 `RECENT_LOGIN_REQUIRED`); other accounts → own dashboard reads and the removal of their own passkeys; anonymous → claim ticket only. An INVALID token is never rescued. Each fallback logs `event=app_check_auth_fallback` with tier, `client_error` (`X-AppCheck-Error`) and User-Agent
- Account erasure (`DELETE /api/users/me`) always needs a recent sign-in (`ERASURE_MAX_AUTH_AGE_SECONDS`, own window, not the admin one), App Check or not; guests are exempt (their `auth_time` never moves). Same 403 `RECENT_LOGIN_REQUIRED` as the admin step-up (`RecentLoginRequiredError`; the client reads it with `isRecentLoginRequired`, `lib/api-client.ts`). Registering or removing a passkey (`/api/passkey/register/*`, `DELETE /api/passkey/credentials/{id}`) needs it too, with the same window, guests included; `/api/passkey/authenticate/options` answers the same for everyone and names no passkey
- CORS whitelist for Vercel deployments — update `main.py` for new domains

## ADK Settings (.env)
- Chat agents share `LLM_TIMEOUT_SECONDS` / `LLM_RETRY_ATTEMPTS` (production 20 s × 2, per attempt; a `ReadTimeout` before the response headers is retried, a stall after the first chunk is not); the quote agent has its own `LLM_RETRY_ATTEMPTS_QUOTE` (default 3, independent of `LLM_RETRY_ATTEMPTS`: to stop every retry set both to 1. Why: the quote model sometimes stalls until the timeout, the retry answers in seconds — logs 16–30 Nov 2026) and its own `LLM_TIMEOUT_SECONDS_QUOTE` (default 30 s, always wins over `LLM_TIMEOUT_SECONDS` for the quote agent; None falls back, from code only. Why: gemini-4-hydrogen takes 10–22 s, at 20 s every attempt of a turn could time out — logs 2 Dec 2026. Keep timeout × attempts well under the 180 s turn limit in `adk_orchestrator.py`)
- `ADK_LOCATION` does NOT select the Gemini region (only a tracing label). The Gemini backend is chosen by the
  google-genai client from `GOOGLE_GENAI_USE_VERTEXAI` / `GOOGLE_CLOUD_PROJECT` / `GOOGLE_CLOUD_LOCATION`;
  production uses `GOOGLE_CLOUD_LOCATION=global` (since 2026-11-20: `eu` is 10-20x slower for gemini-3.8-flash, but keeps data in the EU; europe-west1 does not serve Gemini 3.x) — see `deploy/gemini-vertex-eu.sh`

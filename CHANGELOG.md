# Changelog

All notable changes to this project are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- **Questions about windows only the photo shows**: once the draft is saved, the chat asks a single
  time whether to change all the windows seen in the photo, or a door-window the client never
  mentioned, and a short answer updates the draft. When the number or the size of the windows was
  never given, the client is told that a standard window is counted and the request is not held back.
- **The summary card waits for the answer**: while the chat asks about the windows of a photo, the
  card with "Invia richiesta" appears only after the reply, or after two minutes of silence with the
  question repeated above it. Reloading the page, or leaving it while the card waits, shows it at
  once. The card also says which windows are counted as standard ones.
- **Structured events for request checks**: content checks and App Check tokens now log one event per
  failure with a closed set of fields, each chat turn counts its content checks, and
  `deploy/observability/apply.sh` creates the matching metrics and alerts. The script also updates
  the existing alerts, keeps their notification channels and has a `--dry-run`.
- **Project files and chat history reads**: two read-only routes return the owner's project files,
  each with a fresh link, and the latest chat messages. The site does not use them yet.

### Changed
- **Portfolio photos use static links**: new gallery photos are published and served from static public
  links, in the console and in `scripts/add_portfolio_project.py`; `scripts/migrate_portfolio_links.py`
  moves the existing ones and can go back. Links already saved stay valid. The photos are now
  cached for one hour instead of one year.
- **Clearer error when the profile photo cannot be uploaded**: if the security check fails, the message
  says what to do instead of a generic "try again".
- **Videos are prepared on the device before the upload**: where the browser can, a video is cut to
  the chosen part and converted to 720p MP4, so a phone video of up to 1 GB can be picked (100 MB
  elsewhere). The dashboard now asks which part to keep, up to 60 seconds, as the chat does.
- **Files uploaded from the dashboard reach the chat**: once a batch of photos, videos or PDFs is
  uploaded, the chat opens and the assistant looks at them.
- **Dashboard & large-file uploads**: Route dashboard uploads through the backend API, support
  resumable uploads for large videos and PDFs, align App Check headers in upload hooks, remove
  underlying Storage objects on file deletion, and tighten Storage write rules.
- **Daily allowances, room cap, chat payload bounds, and helper output caps**: aligned daily
  per-tier allowances for voice dictation and registered chat turns, reduced the per-project room
  limit from 30 to 15 (keeping existing projects and guest-to-account merges working), tightened
  chat message length and window limits with matching frontend guards, and set explicit
  `max_output_tokens` caps with uniform `llm_output_truncated` telemetry across all non-chat
  model helpers.
- **PDFs need a completed check in production**: when the document check is not available, the client
  is asked to try again later.

### Fixed
- **App Check verification off the event loop**: a slow download of the public keys no longer holds
  the other requests of the same instance. `APP_CHECK_ALLOWED_APP_IDS` can list the accepted
  Firebase apps.
- **Video-only messages in chat**: sending a video without text now goes through instead of being
  silently blocked after clearing the composer preview.
- **Videos and PDFs in the gallery viewer**: videos now play in a native player with inline mobile
  playback outside the zoom gesture container, and PDFs show a clean document panel with an open or
  download action instead of a broken image element.
- **Video upload size limit**: aligned client-side video validation and chat menu copy from 50 MB
  to 100 MB to match the upload schema and backend limit.
- **Card choices nobody said**: the analysis now says where each floor, wall, window or boiler
  choice comes from, and one without the client's words (or, for the walls only, the photo) falls back
  to the saved choice or to the default, and the technician is told. Before, such a choice could change
  lines and price while the card read "dalla tua descrizione". Walls read from the photo now show
  "dalle tue foto" and are flagged to the technician.
- **Restarting a room no longer empties the quote**: only that room's lines leave the draft. The
  other rooms keep their lines, works quoted by hand and technician lines even when none of them has
  saved choices. The restarted room's debris comes off the site lines, and the technician is asked to
  check the site lines that may still be its own.
- **Site debris after a change on the quote card**: choosing to lay the new floor over the old one,
  or restarting a room, now also removes the container and trip lines that are no longer needed, as
  the chat already did. Lines added or edited by the technician stay. A quote that also holds a room
  or an older request with no saved choices can still keep its previous site lines.

### Security
- **Origin protection (Vercel → Cloud Run)**: added raw-ASGI `EdgeOriginMiddleware` (gated by
  `ENFORCE_EDGE_SECRET`, fail-closed at startup and runtime) to block direct `*.run.app` requests
  bypassing Vercel's WAF, sent `X-SYD-Edge-Secret` from server-side ISR fetches (`company-info`,
  `portfolio`, `testimonials`), stripped client-supplied `x-syd-edge-secret` headers in `vercel.json`
  before setting the secret, rejected duplicate edge-secret headers, and removed `*.run.app` from
  frontend CSP `connect-src`.

## [4.7.0] — 2026-12-29

### Added
- **Floor and lift**: the floor the client names in the chat (both floors for a home on two floors)
  and whether there is a lift are kept with the house, follow it into a new chat and are shown to the
  team in the quote dossier. The team is told to check when windows go upstairs without a known lift,
  or when the answers do not agree. The total does not change.
- **Package choices on the confirmation card**: for floor, kitchen floor, walls, heating and windows
  the card and the room sheet show what the estimate assumes (take the old floor off or lay over it,
  the material, the state of the walls, the boiler, the frames), marked as a default or as taken from
  the description. The client changes it and the estimate is recomputed without the model. No choice
  holds "Invia richiesta". What was saved there wins over the chat, and the team is told when a new
  analysis says otherwise.
- **Windows from the photo**: when the client gives no window sizes, the estimate takes them from
  the room photo, else the reserve as before, and the team is told to check them. What was said
  on the card or in the chat stays ahead of the photo, and a kind of window the client did not ask
  is never added from it, nor is the number of windows: the team is told to ask.
- **Windows on the confirmation card**: the client reads each row of windows (kind, number, width and
  height, opening) on the card and on the room sheet, changes it, adds one or takes one out, and the
  estimate is recomputed without the model. No row holds "Invia richiesta". What was saved there wins
  over the chat, and the team is told when the chat says otherwise.
- **Passkeys in the profile**: the list with device, activation and last use, and a button
  to remove one (it asks for a recent sign-in).
- **AI transparency**: SYD presents itself as an AI assistant and says so when asked, and the
  renders carry "Immagine generata con IA" in the chat, in the house and room pages and enlarged.
- **One chat, one quote (backend)**: a client can start a new chat, which keeps only the address and
  the house data, and go back to an earlier one with its messages, rooms, photos and quote. The chat
  they leave is closed to them and to SYD until they open it again; the team goes on with its quote.
- **One chat, one quote (site)**: the chat menu has "Inizia nuova chat", in place of clearing the whole
  chat, and "Le tue chat", the list to go back to an earlier one with one click. "Preventivi" shows the
  quotes of the other chats, drafts included, with their photos. The team sees when the client has
  opened another chat and the client's other quotes.
- **The client's requests checked in the draft (admin)**: "Da verificare" now says when a line goes
  against something the client wants to keep or leave alone, when only a part of a work was asked,
  and which requests found no place in the draft. Lines and amounts stay as they were, with
  one exception: moving a drain is left out when the client wants it where it is, and "Da
  verificare" says so. A line already in the quote is never taken out.

### Changed
- **SYD's questions**: one question per turn, in order, asked once: the town, the works, the choices
  that change the price, the measures and, for windows, the floor and the lift. What the house or the
  chat already says is not asked again, and a doubt is asked instead of guessed. Before registering
  new windows SYD asks material and opening, number and size, floor and lift; "prepara pure" skips
  them. When the chat contradicts the windows confirmed on the card, the client reads that the card
  holds.
- **Cheaper AI calls**: renders are generated at 1K as JPEG, chat videos are read at one frame every
  two seconds, a plain "grazie" about a quote is answered without a model call and chat answers have
  an output limit. The cost of renders and voice dictation is now logged.
- **Photos read by SYD**: chat photos are reduced and turned upright before SYD sees them, and
  one over 50 megapixels is not read: SYD asks for a smaller one. For the room measures, the other
  photos are compared with the first one all together, at most three photos a room instead of four.
- **Windows priced by the square metre**: the code computes their area from what the client said,
  else from a fixed size, so an unknown number or size no longer stops the draft. PVC casement
  windows and French windows are priced (library 3.1.0); sliding, aluminium, wood and mixed ones are
  quoted by the team, which reads their area and the regional price range. A colour other than
  white or brown only raises the top of the price range. Window works are no longer also priced
  from the regional price list.
- **The technician's prices and works in the quote**: bathroom, kitchen, floor, walls, heating,
  insulation and doors use the confirmed prices, with no waste added. The client's supplies
  (bathroom fixtures, shower tray, radiators, doors, tiles) are not included. The bundled price book
  drops the replaced codes and the library is 3.0.0:
  quotes already sent do not change, open drafts take the new prices when computed again.
- **The client's quote in plain words**: the PDF and the site describe each work with its total,
  give an amount per room, what is not included and a note that prices are indicative. Quantities,
  unit prices and price-book codes stay with the team. PDFs already sent do not change.
- **Slow replies in the chat**: when SYD writes nothing for a few seconds, also halfway
  through a reply, it says "Ci sto ancora lavorando…" while it goes on with the answer.
  While it looks something up or prepares a quote, the chat says what it is doing.
- **Several photos in one message**: SYD now files them in their rooms and
  describes each in one line in the same reply.
- **Sending a quote again (admin)** waits until the previous email has left; a message
  says to try again later. An email more than 10 minutes late no longer blocks the
  quote: a new send or a revision cancels it.
- **What a render shows and what the quote covers**: under an enlarged render and under a reply
  that shows one, a note says that furniture and appliances are illustrative. The team is now
  warned about "leave alone" requests also for the hob socket, the inner insulation and the
  kitchen wall smoothing.
- **Debris containers in the quote**: a chat without rooms now pays whole containers instead of a
  fraction of one, and a container already in the quote counts only for the debris it takes away
  when a later draft adds more.

### Removed
- **Quote notifications switch in the profile**: it saved a choice that no email took into account.

### Fixed
- **A turn with no reply says so**: when SYD stops without writing anything or running any action,
  the chat shows an error with "Riprova" instead of nothing.
- **Windows on the confirmation card**: saving from a card that is no longer up to date no longer
  erases the rows the client never saw (added by the chat or from another device meanwhile). Nothing
  is written, the card is read again and asks to check the rows and confirm again.
- **Quote**: a line of the whole home (debris container, electrical panel, boiler) that the
  technician corrected, moved or took out is no longer counted again or brought back when the
  quote is recalculated.
- **House details**: the form stays open, with what is being written and the outcome of the save,
  when the house cannot be read again. The fields not being edited follow newer data, instead of
  overwriting it on save, and "Ripristina Campi" goes back to the last save.
- **Room measures from a photo** take about half the time to estimate, and are taken only for a
  quote: a rendering or an analysis starts none. When the quote starts, every room is measured; a
  room whose floor and walls the client gave is not, unless windows are still to size.
- **Clearing the chat** on one device also clears it on the others: a browser that had the
  old messages kept showing them.
- **Quote change after clearing the chat**: "La modifica è pronta" goes away with the chat (or
  the room) it was asked in, instead of staying on the card with its button.
- **Quote changes**: a room already in the quote stays as it is when the change is about other
  rooms; it leaves only when the client asks to remove it.
- **New works in a quoted room** are added to the ones already in the quote, which no longer
  disappear when the client asks for something else there or has cleared the room's chat.
- **Quote sections**: "Generale" is no longer listed twice in a change.
- **Chat on several devices**: the selected room is the last one used in the chat, instead of the
  one each device remembered.
- **New rooms in a quote**: works asked in a room the quote does not have yet are prepared,
  instead of being answered with "dimmi cosa vuoi cambiare".
- **"In quale stanza?"** is asked only when nothing says it: the photos of the message and what the
  client wrote later count too.
- **"Voglio ridipingere"** no longer starts a rendering by itself: SYD first asks whether the client
  wants a rendering, a quote or only an analysis.
- **Client messages**: measures written with a fraction ("2½ m") keep their value, and
  ordinary words are no longer removed when the client is called Dan.
- **Tax bonuses in the chat**: the spending ceiling is 96,000 euros for second homes too, and
  the 2026 Ecobonus is 50% / 36%, with no deduction for fossil-fuel boilers. The old figures
  were wrong.
- **Tax bonuses in the blog**: the two articles give 50% for the owner's main home and 36%
  otherwise, for the Ecobonus too, and no longer list boilers or rates for 2027.
- **Voice dictation in the chat**: transcribed text now lands in the compact single-row
  input at the same height as typed text, instead of stretching the box tall.
- **Videos in the chat**: in its replies SYD watches only the part chosen in the trimming
  window, at most 60 seconds, for each video attached. AVI files, which it cannot read, are no longer offered.
- **House details**: once saved, they are shown and can be edited again. The budget can be
  up to 100 million euros.
- **"Riprova" in the chat**: a message sent again keeps its photos and stays one message.
- **Lines edited by the technician (admin)**: they stay in the draft when the client confirms a
  room's card, with their price and quantity. "Da verificare" says when the calculation now
  gives another quantity, or when the client keeps that element.
- **Lines taken out or moved by the technician (admin)** no longer come back, nor are counted
  twice, when the client asks for works in another room or confirms a room's card.
- **Lines taken out or moved by the technician (admin)** stay out also when the chat analyses their
  room again. "Da verificare" says when the new analysis gives one again: the client may have asked
  for it.
- **Works the technician took out, asked again**: when the request has nothing else, the chat says
  they were not put back and that SYD Bioedilizia will decide, instead of "Ho preparato la modifica".
- **Changes of the client applied by the technician (admin)** stay in the quote when the client then
  asks for works in another room or confirms a room's card: the works they added no longer disappear,
  and the ones they took out no longer come back.
- **Lines of the technician in a chat without rooms (admin)**: a line they corrected, added or
  took out no longer goes back to the calculated one when the client confirms the card or asks the
  chat for the quote again. "Da verificare" says when the calculation gives another quantity.
- **Quote emails (admin)**: a send that was interrupted is tried again on its own; after
  the last attempt it shows as failed, and the quote can be sent again. `ResultUnknown`
  means that the client may have received it: ask before sending again.
- **"Riprova" sends the same turn**: photos, PDFs and videos go again, from the room they were sent from.

### Security
- **Activating Face ID / fingerprint sign-in** asks for a recent sign-in, like
  deleting the account; the sign-in options no longer depend on the account.
- **Photos** over 50 megapixels are refused at the upload and before a render, with a
  message that says what to do; the daily allowance is given back.
- **Chat attachments per message**: at most 10 files and 50 MB together, and each
  file is read once.
- **Quote PDFs** are no longer listed or read by the chat assistant.
- **Photos and PDFs of past messages** kept in memory by the chat are now bounded;
  the oldest leave first.
- **Log messages and validation errors** have a bounded length; emails, phone numbers and
  tokens are still masked.
- **Extra fields of the logs** are masked and bounded like the messages; the request id is
  readable again. The email searches take a time proportional to the text.

## [4.6.6] — 2026-12-23

First release cut with the rule in [CONTRIBUTING.md](CONTRIBUTING.md#versioning).
It collects everything since 4.4.6; the numbers in between were only used in
internal notes.

### Added
- **Voice dictation in chat** (#774): `POST /api/transcribe`, 60 s per clip, audio
  kept in memory only.
- **Editorial home page** (#726–#733): scroll sequence, portrait hero photo, light
  layout without Three.js or GSAP.
- **Room cards in chat** (#673–#676, #775–#785): clickable room sheet, rooms created
  from the conversation, per-room filter and clear/restart, compact composer.
- **Quote sent only by the client's button** (#673, #700), AI revision proposals for
  the team (#651, #653), and the client chat in the admin dossier (#654).
- **Regional price list as a fallback** in the admin draft, with its source (#713).
- **PDF uploads up to 15 MB**, large ones scanned part by part (#770).
- **Daily caps** on chat turns, quote analyses, uploads and renders, also per
  network for guests (#756, #758, #759, #765).
- **FAQ "Guida ai lavori"** and the blog guide on the order of works (#716, #717).
- **Dead-code checks** (`knip`, `vulture`) and `npm run contract:diff` (#699, #764).
- **ADR-001** on real-time Firestore reads, back in the repository.
- **One home chat per user & multi-room projects** (Phases 138–139): a single
  persistent home conversation per user (`users/{uid}.chat_id`), guest-to-account
  conversation transfer on sign-in (`/api/guest-claim`), rooms subcollection
  (`projects/{id}/rooms`) with per-room briefs (`room_brief.py`), background photo
  measurement (`room_photo_vision.py`), room-aware history compaction
  (`compaction.py`, threshold 13k tokens), and ADK tools `select_room`,
  `assign_media_to_room`, `rename_room` and `get_room_context`.
- **Deterministic quote engine & confirmation cards** (Phase 140): typed room
  intervention specifications (`RoomInterventionSpec`) expanded in `Decimal`
  against the assembly library (`renovation_assemblies.json` v2.0.0) and the live
  price book (`intervention_expansion.py`), interactive chat confirmation cards
  for per-item measures and works (`PUT /api/quote/{id}/confirmation-cards`)
  that recalculate drafts without calling the LLM, code-enforced explicit client
  consent before sending (`send_consent.py`), quote state-machine step logging
  (`quote_step.py` / `QuoteStepPlugin`), and an approval diff ledger
  (`learning_ledger`) recorded in the approval transaction.
- **Central company profile ("scheda società")** (Phase 141): single source of
  truth on Firestore (`app_config/company_info`, seeded from
  `company_info.seed.json` with 121 served municipalities) with a 9-tab admin
  editor (`/admin/company`) supporting ETag concurrency and version history,
  public and admin endpoints, dynamic injection into all four ADK agents,
  `get_company_info` and `check_service_area` tools, clickable chat contact links
  and downloadable vCard (`/syd-bioedilizia.vcf`).
- **Brand system & light theme** (WCAG 2.2 AA): W3C DTCG + OKLCH semantic role
  tokens (`web_client/brand/`), build-time contrast gate, generated CSS/TS/backend
  brand assets (`npm run brand:build`) for the site, quote emails and PDF,
  `Playfair Display` / `Lato` / `Red Hat Display` (`wordmark`) typography, and a
  blocking `axe-core` WCAG 2.2 AA audit in both Playwright CI suites (`smoke` and
  `authed`).
- **Authentication & GDPR lifecycle hardening**: enforced password complexity
  checklist, exponential lockout and anti-enumeration error mapping, in-app
  `/auth/action` handlers (`resetPassword`, `verifyEmail`, `recoverEmail`),
  global session revocation (`POST /api/users/me/sessions/revoke`), per-device
  passkey enrollment cookie (`syd_passkey_device`), and automated GDPR account
  inactivity and retention pipeline (`/internal/lifecycle/run`).
- **Pre-PR preflight & telemetry v2**: `npm run preflight` (and `preflight:fast`)
  running CI parity checks on changed areas, structured log `severity` and
  `session_ref` hashing, `chat_turn_failed` / `Cloud Run 5xx` / `/health` uptime
  alerts, and `infra/monitoring/setup_telemetry.ps1` provisioning a BigQuery
  telemetry sink (`syd_telemetry`), 11 token/latency/tool/cost distribution
  metrics and the Cloud Monitoring KPI dashboard (`syd-agents-dashboard.json`).
- **Admin console** (`/admin`, admin-only): quote inbox and dossier (client,
  request, photos and renders, revisions, item editor, approval and sending,
  review of an already sent quote), AI price book on Firestore with versions and
  a price book editor, KPI dashboard, portfolio with uploads,
  testimonials and GDPR tools. The old Streamlit console is gone.
- **Quotes**: sequential `PRV` quote numbers, AI drafts that never overwrite the
  admin's work, PDF v2 and email templates with terms and a legal notice.
- **Transactional email outbox** (`src/services/email/`): Brevo and SMTP
  providers, retries driven by Cloud Tasks (no periodic job), dead-lettering,
  Brevo delivery events. A dead-lettered email logs `email_dead_letter` and
  triggers a Cloud Monitoring alert to the admin.
- **Observability and deploy scripts** (`backend_python/deploy/`): per-turn chat
  latency log (`chat_turn_timing`), log-based metrics, "Chat TTFT p95 > 3s" and
  "Email dead-letter" alerts, Cloud Run runtime configuration, email outbox
  infrastructure and the Vertex AI switch, documented in `deploy/README.md`.
- **Chat**: token streaming with a stream-then-verify guardrail, smooth text
  reveal, and a Gemini model registry by role (`src/core/models.py`) with no
  hardcoded model IDs. Gemini runs on Vertex AI in the `eu` multi-region.
- **Brand assets**: a clean SVG logo (`syd-logo.svg`) and PNG lockup rebuilt from
  the `SydLogo` component, regenerated 192 and 512 px PWA icons, and a 512 px
  maskable icon declared in the manifest.
- **Blog**: articles are data in `lib/blog/posts/`, rendered by one
  `/blog/[slug]` route.
- **Contract tests**: middleware order, the API error envelope, CORS headers on
  error responses, build context (`.gcloudignore` against `.dockerignore`), AST
  log-ID guard (`test_log_no_ids.py`), shared Decimal money vectors, and an
  `EvalSet` schema test for the ADK eval files.
- **CI hardening**: least-privilege `permissions` and `concurrency` (cancel
  in-progress) on all GitHub Actions workflows; all actions pinned to full
  commit SHA.
- **Frontend CI**: production `next build` step now runs in `frontend-checks`.
- **Backend type gate**: pyright runs in `basic` mode (`pyrightconfig.json`) with
  every bug-catching rule ratcheted to `error` and zero findings in `src/`.
- Repository governance: `LICENSE` (proprietary), `CONTRIBUTING.md`,
  `.github/CODEOWNERS`, and this `CHANGELOG.md`.

### Changed
- **No prices in the client chat** (#712).
- **Client area and admin console** redesigned (#677, #685, #686).
- **Required checks** on `main`: CI workflows start on every PR (#772).
- **One version** for the whole repository; the backend reads it from
  `pyproject.toml`.
- **Runtime**: backend production Docker image and CI now run **Python 3.15**
  (`python:3.15-slim-trixie`, `.python-version`), with ADK evaluations isolated
  in `backend_python/.venv-eval` on Python 3.14 (`scripts/run-evals.mjs`).
- **Website & portfolio UX**: photo-only homepage project carousel with
  on-demand description and `"Esempio"` badges (`ProjectCard.tsx`), unified
  floating `ChatToggleButton` and `openChat()` helper, revamped `/faq` with
  `FAQExplorer` and `CompanyContextStrip`, and working hours in the footer.
- **Render latency**: architect vision input downscaled to 1024 px with a 12 s
  clean fallback preserving user instructions, removing 180 s I2I render hangs.
- **Middleware order**: `RequestID`, `SecurityHeaders`, `CORS`,
  `GlobalErrorCatcher`, `AppCheck`, `Idempotency`, `Metrics`. App Check
  rejections and unexpected 500 errors now carry `X-Request-ID` and the security
  headers, and CORS headers, so a browser can read the error envelope.
- **Performance**: backend cold start from about 16 s to about 5 s, bounded
  per-step warm-up when the instance starts, Vercel functions in Europe.
- **Gallery metadata editor**: `POST /api/update-file-metadata` is mounted under
  `/api` (reachable through the `/api/py/*` rewrite), restricted to the caller's
  project media, and the hook uses `fetchWithAuth`, which adds the App Check token.
- **ADK evals**: the eval sets use the snake_case `EvalSet` schema that
  `google-adk` 2.x validates (including 15 multi-room sets under
  `tests/evals/multi_room/`), and `run_evals.py` exits with a non-zero code on
  any error.
- **Frontend**: Node.js 24.12 baseline (npm 11 lockfile), Firebase JS SDK 13,
  Framer Motion 14, AI SDK 7.
- **Docker**: backend image builds with `uv sync --no-dev --locked` — dev
  tooling (pytest/ruff/pyright/pip-audit) is excluded from the production image
  and the build fails on `uv.lock` drift.

### Removed
- **Husky and lint-staged**: the hook was never active; `npm run preflight` and CI
  are the gate.
- **Unused code**: the 7-day PDF link (#792), the chat history route (#760),
  Perplexity and `get_market_prices` (#708), the reCAPTCHA v3 fallback (#735).
- **Quote batches** (Phase 138): quotes are submitted directly for the home
  project (`batch_id`, batch endpoints and batch admin views removed).
- **Passwordless Magic Link & Apple sign-in**: removed in favor of hardened
  Email/Password, Google OAuth (with same-domain `/__/auth/*` proxy and
  `X-Frame-Options: SAMEORIGIN` on the auth handler) and WebAuthn passkeys.
- **Dead code** (issue #480): the CAD/DXF engine and the `ezdxf` dependency, the
  legacy prompt builder (`src/prompts/builder.py`, `system_instruction.py`,
  `system_prompts.py`, `components/tools.py`), `src/models/reasoning.py`,
  `src/utils/async_utils.py` and a LangGraph-era test fixture.
- **Debug and test routes** (`/api/test/*`, `/api/debug/logs`) and the TestSprite
  suite.
- **n8n and Supabase** (Phase 129): the agent tool `trigger_n8n_webhook`, the
  legacy chat lead form / `POST /api/submit-lead`, the inbound
  `POST /webhooks/n8n` callback (no caller; it bypassed App Check), the
  `N8N_*` settings, `DeliveryError`, and the `n8n/`, `n8n_workflows/` and
  `supabase/` folders. Quote emails already run on the native transactional
  outbox (Phase 128).

### Security
- **Security audit of 2026-12-18** (SEC-01 to SEC-13, #751–#771): file metadata,
  profiles and preferences written by the backend only, uploaded PDFs scanned by
  Model Armor before storage, images only from the project's buckets, client IP
  trusted only from Vercel, no Firebase service account key on Cloud Run and no
  Admin SDK in the frontend.
- **Log identifier masking**: raw project/session UUIDs and user UIDs removed
  from application log calls, masked as `[ID]` by `JsonFormatter` and guarded by
  `test_log_no_ids.py`; conversations correlate through `session_ref`.
- **Model Armor** blocked nothing in production: the verdict was read with
  `"MATCH_FOUND" in str(enum)`, and `str()` of a proto-plus enum returns its
  number. It now compares the enum name.
- **Session and file ownership**: `/chat/stream` and `/api/upload/image` return
  403 for another user's session, ADK tools use the identity from
  `tool_context`, renders are blocked for anonymous users and `storage.rules`
  allow only the project owner. The rules are tested against the emulators in CI.
- Dependabot queue drained; `js-yaml`, `opentelemetry`, `pyasn1`, `pypdf`,
  `joserfc`, `authlib`, `dnspython`, `msgpack`, `filelock`, `pillow`, `certifi`,
  `next` and `click` advisories resolved. `npm audit` and `pip-audit --strict`
  both clean.

## [4.4.6] — 2026-06-29

### Added
- Model Armor audit & hardening: template `syd-guardrail-v1` verified live in
  `europe-west1` (7 filters + always-on CSAM), multi-language detection, and
  audit-trail logging.

### Fixed
- Corrected `MODEL_ARMOR_LOCATION` in `.env.example` (`us-central1` →
  `europe-west1`) to match the deployed template.

## [4.4.5] — 2026-06-06

### Security
- Resolved 80 Dependabot alerts across the Python (`uv.lock`) and npm
  (`package-lock.json`) trees, including critical `protobufjs` and `google-adk`
  advisories.

### Changed
- Migrated to `google-adk` 2.x (required to obtain `starlette ≥ 1.0.1`).
- Renamed webhook HMAC headers `X-N8N-*` → `X-SYD-*` (vendor-neutral).

## [4.4.3] — 2026-05-10

### Added
- RAG pipeline completion: full Prezzario Lazio 2023 ingestion (2,859 unique
  articles) into the `prezzario` Pinecone namespace.

---

[Unreleased]: https://github.com/ionmidori/SYDBioedilizia/compare/v4.7.0...HEAD
[4.7.0]: https://github.com/ionmidori/SYDBioedilizia/releases/tag/v4.7.0
[4.6.6]: https://github.com/ionmidori/SYDBioedilizia/releases/tag/v4.6.6

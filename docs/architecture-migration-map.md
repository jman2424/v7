# Vertex Seven (V7) Architecture & Migration Map

Last updated: 2026-12-16
Repository: `jman2424/v7`
Baseline `origin/main` commit: `b4a1995` (Merge PR #39 `dot/whatsapp-public-action-links`)

---

## 1. Baseline & What Is Actually Live (2026-12-16)

### Repository & Deployment Snapshot
- **Branch / commits:** `origin/main` is at `b4a1995` with green CI (`CI`, `Security`, `Business reliability`). The latest Codex run (`PR #39`) is complete.
- **Open PRs at baseline:**
  - `#36` `fix/vertex-internal-whatsapp-access` (partially superseded by `5f02ec2` merged in PR #37; verify before closing/merging)
  - `#35` `fix/v7-owner-operations`
  - `#31` `dot/v7-payment-policy-dec11`
  - `#28` `fix/mobile-sign-in`
  - `#26` `fix/widget-reply-recovery` (draft)
- **Live production (`https://vertex-seven.com`):**
  - Served via Cloudflare (`CF-Cache-Status: DYNAMIC`) in front of Render Starter (`render.yaml`: 1 Python Gunicorn worker, `WEB_CONCURRENCY=1`, `WEB_THREADS=2`, `gthread`).
  - Live `/pricing` and `/ai-usage-pricing` include `+ £10 / month AI credit` and `monthly scheduled AI credit` (`c0e5ab0` / `24e4bb4` era).
  - Live `/console/` asset manifest does **not** yet include `ChannelActivity.*.css` — meaning **PRs #37 (`fix/channel-evidence`), #38 (`fix/voice-turns`), and #39 (`dot/whatsapp-public-action-links`) are merged on `main` and migrated on Supabase, but not yet deployed to Render.**
- **Live Supabase PostgreSQL (`v7_private` schema with forced RLS):**
  - Up to date through `20261214084351` (`channel_activity_20261214090000`) and `20261211192924` (`monthly_credit_plan_choices`).

### Feature Maturity Matrix

| Component / Capability | Status | Real Runtime Path | Notes |
|---|---|---|---|
| Public marketing site (`/`, `/pricing`, `/ai-usage-pricing`, `/contact`, legal) | **Live** | Flask Jinja (`routes/public_seo_routes.py`, `dashboard/templates/*.html`) | Uncached at Cloudflare (`DYNAMIC`); shares the 2 Gunicorn threads with live chat & webhooks. |
| Website chat widget & `/chat_api` | **Live** | `dashboard/static/js/widget.js` (62.6 KB raw) + `routes/webchat_routes.py` → `handlers/handler_v7.py` → `service/grounded_conversation.py` → OpenAI | Standalone vanilla JS embed (`/widget.js?tenant=...`) with dynamic theme & origin checks. |
| Owner Console (`/console/`) | **Live** | SvelteKit 3 + Svelte 5 + TypeScript 6 + Vite 8 (`frontend/`, `@sveltejs/adapter-static`) served by `routes/owner_console_routes.py` | Already SvelteKit, but `Console.svelte` (2,553 lines) bundles 35+ screens and 35 CSS sheets into a single 564 KB initial JS chunk. |
| Stripe billing, AI Budget & Monthly Scheduled AI Credit | **Live** | `routes/billing_routes.py`, `routes/ai_budget_routes.py`, `service/subscriptions.py`, `service/usage_payments.py`, `service/usage_wallet.py` | Separate `platform` and `ai_monthly` subscriptions; opt-in `V7_STRIPE_AUTOMATIC_TAX` (`false` by default). |
| WhatsApp (Meta Cloud API & Twilio) | **Live (every plan & internal V7 workspace)** | `routes/whatsapp_routes.py` → `service/webhook_inbox.py` → `handlers/handler_v7.py` → `connectors/whatsapp.py` | Meta Cloud API is primary for V7; Twilio WhatsApp stays separate via `WHATSAPP_PROVIDER_MODE` and dedicated route maps. |
| Support Email (Resend inbound/outbound) | **Live (Business+)** | `routes/business_channel_routes.py` → `service/business_operations.py` → `service/channel_worker.py` → `connectors/business_email.py` | Signed Resend webhooks, approval/review workflow, delivery receipts in `channel_activity`. |
| Phone AI Receptionist (Twilio Voice `<Gather>` / Polly Neural) | **Internal Beta / Experimental (Scale)** | `routes/business_channel_routes.py` → `service/business_operations.py` → `service/channel_worker.py` (no streaming audio) | Uses Twilio STT + Amazon Polly Neural TTS + `<Pause><Redirect>` HTTP polling (1–2s steps). Zero raw audio DSP in Python. |
| Vertex MCP & REST API (`/mcp`, `/api/v1`) | **Live / Beta** | `routes/mcp_routes.py`, `routes/mcp_oauth_routes.py`, `routes/vertex_api_routes.py` | Shares auth and dispatcher over Flask. |
| Live Streaming Phone Audio (Twilio ConversationRelay WebSockets) | **Planned (not built)** | Gated behind future `V7_PHONE_RELAY_ENABLED` | Do not prototype Rust/WebSockets until live `<Gather>` call timings prove streaming is required. |

---

## 2. Measured Latency Baseline & Real Bottlenecks

### Measured Numbers (2026-12-16)
> Verification labels: **Live HTTP** = read-only GET against `https://vertex-seven.com`. **Local Synthetic** = Flask `test_client()` against local SQLite with zero external LLM calls. **Real customer delivery** (Meta/Twilio/Resend/OpenAI round-trip) is NOT claimed from synthetic tests.

| Path | Environment | Measured Result | Where Time Goes |
|---|---|---|---|
| `GET /health` | Live HTTP / Local | Live: `361 ms` (first connect) · Local: `0.39 ms` p50 / `1.50 ms` p95 | TLS + Cloudflare → Render Starter hop |
| `GET /` | Live HTTP / Local | Live: `309 ms` (`CF-Cache-Status: DYNAMIC`) · Local: `5.99 ms` p50 / `69.06 ms` p95 | Every visitor misses Cloudflare cache and hits 1 Python worker |
| `GET /pricing` | Live HTTP / Local | Live: `136–210 ms` (5 warm runs, `DYNAMIC`) · Local: `2.42 ms` p50 / `20.16 ms` p95 | Uncached dynamic HTML render on Render |
| `GET /widget.js?tenant=EXAMPLE` | Live HTTP / Local | Local: `35.80 ms` p50 / `48.68 ms` p95 (`17.4 KB` bootstrap) | Re-reads tenant branding/config per request; uncached at Cloudflare |
| `POST /chat_api` (deterministic greeting, 0 LLM calls) | Local Synthetic | `218.26 ms` total (`authentication` 10ms, `request_limits` 33ms, `transport_inbound` 13ms, `business_snapshot` 10ms, `memory_read` 7ms, `activation` 9ms, `dispatch` 24ms, `crm` 12ms, `memory_write` 7ms, `transport_outbound` 13ms) | ~10 sequential DB/state reads+writes per turn; over network to Supabase Postgres this dominates pre-model latency |
| `POST /channels/phone/turn` (public catalogue shortcut) | Local Synthetic | `43.8–43.9 ms` median / `49.5–53.3 ms` max (0 worker calls) | Fast deterministic path avoids polling |
| `POST /channels/phone/turn` (worker-backed LLM turn) | Architecture Analysis | `+1,000–2,000 ms` minimum artificial `<Pause>` delay + OpenAI (`700–2,500 ms`) + Twilio STT (`~500–800 ms`) + Polly TTS (`~300–500 ms`) | `<Pause length="1"><Redirect>` polling loop + LLM round-trip, NOT Python CPU |
| App cold start (`create_app()`) | Local Synthetic | `638.12 ms` | Python imports + blueprint/storage setup |

### Codebase Size, Duplication & Risk Hotspots
- **Total codebase:** ~45k lines of Python (`service/` 28.9k, `routes/` 6.8k, `handlers/` 3.9k, `retrieval/` 1.8k, `connectors/` 1.6k, `app/` 1.0k), 11.3k lines SvelteKit/TS (`frontend/src/`), 3.6k lines templates/CSS/widget JS (`dashboard/`), 33.2k lines tests (`tests/`).
- **Top monoliths / risky change zones:**
  1. `frontend/src/lib/Console.svelte` (**2,553 lines**) — eagerly imports 35+ console workspaces into one 564 KB bundle; any edit risks regressing unrelated tabs.
  2. `handlers/handler_v7.py` (**2,511 lines**) + `service/platform_offer_knowledge.py` (**1,380 lines**) + `service/grounded_conversation.py` (**1,216 lines**) — core conversation + grounding + offer logic tightly intertwined.
  3. `routes/admin_api_routes.py` (**1,820 lines**) & `routes/webchat_routes.py` (**1,091 lines**) — large route modules mixing validation, tenancy, and formatting.
  4. `service/subscriptions.py` (**1,067 lines**) — high financial risk; keep surgical and heavily test-gated.
- **Observability gaps found at baseline:**
  - `app/middleware.py` sets `g.request_id` (`X-Request-ID`), `service/chat_diagnostics.py` logs JSON for webchat, and PR #37 added `service/channel_activity.py` for DB delivery milestones — **but** `gunicorn.conf.py`, `routes/whatsapp_routes.py`, `routes/business_channel_routes.py`, and `service/channel_worker.py` did not correlate `request_id` + `trace_id` across HTTP → verification → routing → worker → provider send → delivery receipt.

---

## 3. Target Stack by Component

| Component | Decision | Why (Measured Benefit) | Operating Cost | Coexistence & Rollback |
|---|---|---|---|---|
| **Owner Console (`/console/`)** | **Keep SvelteKit 3 + Svelte 5 + TS; split `Console.svelte` by route + add Tailwind v4 mapped to `--v7-*` tokens** | Already SvelteKit+TS! Splitting `Console.svelte` into lazy route chunks cuts initial JS from ~564 KB to <150 KB and isolates changes per workspace. Tailwind mapped to existing `--v7-*` variables avoids visual drift. | £0 extra hosting (stays static build served at `/console/`). | Migrate one workspace route at a time behind the existing `/console/<section>` paths. Instant rollback via git revert of one route slice. |
| **Customer Chat Widget (`widget.js`)** | **Keep standalone vanilla JS (build-minified / ETag-cached)** | 62.6 KB raw (~18 KB gzipped), zero runtime framework, existing `<script src="/widget.js?tenant=...">` embed keeps working untouched. Adding CDN/ETag caching removes ~36 ms server overhead per pageview. | £0 extra hosting. | Served from same `/widget.js` and `/static/js/widget.js` URLs; version query param `?v=...` rolls back cleanly. |
| **Public Marketing Pages (`/`, `/pricing`, etc.)** | **Keep Flask Jinja + add Cloudflare edge caching (`Cache-Control` + `Vary`)** — *do NOT add a separate Astro app yet* | Live pages already render in 2–6 ms locally; the 140–310 ms live time is purely `CF-Cache-Status: DYNAMIC`. Proper cache headers give <40 ms edge TTFB with **zero second build pipeline, zero template/catalogue drift**, and live `plan_catalog.py` prices always in sync. Revisit Astro only if marketing pages grow into a content-heavy editorial site managed independently from billing/pricing data. | £0 extra hosting (vs. extra CI/Pages deployment + pricing sync risk for Astro). | Toggle cache headers via env/middleware; rollback is one header change. |
| **Core Backend, AI Orchestration, Billing & Channels** | **Keep Python (Flask + typed service modules)** | OpenAI, Stripe, Meta, Twilio, Resend SDKs and 33k lines of security/billing/grounding tests already live here. Speed comes from eliminating sequential DB roundtrips, phone `<Pause>` polling waits, and uncached widget/public hits — not changing language. | £0 rewrite cost. | Modular extraction inside `service/` behind existing Flask blueprints. |
| **Live Phone Audio / Rust** | **Keep PyCA Rust PQC; defer custom Rust service** | `cProfile` on `/chat_api` proved pure Python routing/retrieval takes `<5 ms/req`, while PQC (`ML-KEM-768`, `ML-DSA-65`, `AES-256-GCM`, `Argon2id` via PyCA `cryptography`) already executes in Rust/C. Phone calls have zero Python audio DSP today (Twilio handles STT, Polly handles TTS). Profiling instead uncovered `SafeFormatter` scanning all `os.environ` per log line (`232 µs` → `21 µs`, **11× faster** after snapshot caching) and repeated SQLite WAL PRAGMAs in `AnalyticsService`. Prototype a small Rust WebSocket audio worker *only* if a future ConversationRelay streaming trial saturates Python CPU. | £0 extra service or Cargo/Docker build overhead. | N/A until streaming audio is approved and profiled. |
| **Database & Tenancy** | **Keep Supabase PostgreSQL (`v7_private` + forced RLS `v7.tenant`)** | Proven tenant isolation, atomic ledger/wallet locks, zero data-migration risk. | Unchanged. | All schema changes stay additive-only SQL migrations. |

### Component Interface Ownership
- **Public Pricing & Plan Contract (`service/plan_catalog.py`):** Single source of truth for plan prices, channels, limits, and AI credit packs consumed by public HTML, console API, webchat, WhatsApp, and phone.
- **Channel Activity & Request Trace Contract (`service/request_trace.py` + `service/channel_activity.py`):** Versioned, content-free structured telemetry schema (`v1`) owning `request_id`, `trace_id`, `channel`, `stage`, `outcome`, `reason`, `elapsed_ms`.
- **Console API Contract (`docs/reference/http-routes.md` + `/admin/api/*`, `/billing/*`, `/auth/*`):** Flask owns auth/CSRF/RLS enforcement; SvelteKit console consumes typed JSON DTOs only.
- **Widget Embed Contract (`/widget.js`, `/chat/session`, `/chat_api`):** Backwards-compatible query params (`tenant`), `X-Chat-Session`, `X-Request-ID`, and `V7_HOST_THEME` postMessage.

---

## 4. Phased Migration Order, Measured Results & Rollback

| Slice | Status & Commit | Scope | Measured Before → After | Rollback |
|---|---|---|---|---|
| **Slice 1** | **Done** (`bfdf28a`) | Architecture & Migration Map + Unified End-to-End Trace IDs (`service/request_trace.py`, Gunicorn `rid`, WhatsApp, Phone, Email, Worker) + Pre-Migration Regression Suite (`tests/test_architecture_protection_journeys.py`) | Zero correlated `request_id`/`trace_id` across channel webhooks/worker → 100% correlated single-line redacted `TRACE {...}` JSON from HTTP arrival to delivery receipt; 105/105 protection/channel/docs tests green. | Revert commit. Zero DB/config changes. |
| **Slice 2** | **Done** (`2a959b7`) | Bounded in-request phone turn wait (`V7_PHONE_INLINE_WAIT_MS`, default 1800ms runtime / 0ms tests) + `/widget.js` strong `ETag`/304 + hourly DB write dedup + duplicate `_unavailable_notice` removal + per-request `activation()` memoization + SQLite DDL skip | `/widget.js` local latency: `35.80 ms` p50 / `48.68 ms` p95 → **`21.45 ms` p50 / `25.45 ms` p95** (`-40%` p50, `-48%` p95), and **`0 bytes`** on `304 Not Modified`; fast worker-backed phone turns skip the `1,000–2,000 ms` `<Pause><Redirect>` poll loop; 72/72 Slice 2 + application tests green. | Revert commit or set `V7_PHONE_INLINE_WAIT_MS=0`. |
| **Slice 3** | **Done** (`e239be6`) | Tailwind CSS v4 (`@tailwindcss/vite`, no Preflight) mapped onto `--v7-*` tokens + lazy-load `Conversations`, `WorkspaceHome`, `BillingOverview` in `Console.svelte` + Vite build pruning of unused locale JSON while `consoleLanguageChoice === false` + Tailwind token polish on `ChannelActivity.svelte` | Initial `/console/` bundle: `1,201.2 KB` (`~245.5 KB` gzip JS) → **`605.4 KB` (`92.44 KB` gzip JS)** — **`-49.6%` raw / `-62.3%` gzipped JS**! `0` vulnerabilities (`audit-console-dependencies.mjs`), `0` `svelte-check` errors, 165/165 frontend tests green. | Revert commit; rebuild static bundle. |
| **Slice 4** | **Done** (this branch) | Modularise backend monoliths: extract `handlers/v7_catalog_helpers.py` (`-148` lines from `handler_v7.py`), `routes/admin_channels_api.py` and `routes/admin_platform_api.py` (`-454` lines from `admin_api_routes.py`) preserving identical URLs, endpoint names, and `@bp.before_request` auth. | `admin_api_routes.py`: `2,110` → `~1,656` lines; `handler_v7.py`: `2,768` → `~2,620` lines; zero route/auth/endpoint drift (`test_reference_docs.py` green). | Revert commit; identical public routes restored. |
| **Slice 5 (Conditional)** | **Deferred (Not Built)** | Live Voice Streaming Trial (`V7_PHONE_RELAY_ENABLED`) & Rust evaluation ONLY if live authorised Twilio calls after Slice 2 still show unacceptable speech-end-to-first-audio latency. | Awaiting live authorised call timings after deploying Slices 1–4. | Flip `V7_PHONE_RELAY_ENABLED=false` (keeps `<Gather>` live). |

---

## 5. Verification Honesty Standard

Every verification report in this migration must explicitly state which level was verified:
1. **Green health check** (`/health`, `/ready`) — confirms process is booted; does **not** prove chat, webhooks, or billing work.
2. **Simulated provider / synthetic test** (`pytest` signed Meta/Twilio/Resend/Stripe fixtures) — proves app verification, routing, tenant isolation, deduplication, and response construction locally; does **not** prove external provider credentials or network delivery.
3. **Live production verification** (real authorised WhatsApp message, phone call, email, or £10 Stripe checkout) — the **only** proof of end-to-end delivery.

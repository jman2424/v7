# Known limitations and deferred work

Verified against the code in December 2026. Remove an entry when it is resolved.

## Deployment

- **One web worker.** Conversation memory, rate-limit buckets and the per-tenant
  container cache are held in process memory. Keep `WEB_CONCURRENCY=1` until these
  move to shared storage. The default process uses eight request threads
  (`WEB_THREADS=8`); phone callbacks may hold at most half of them.
- **WhatsApp replies are generated inside the webhook request.** Meta Cloud API
  processing waits for the assistant before returning HTTP 200. Twilio replies
  are returned as TwiML in the same request. Moving generation off the request
  needs a durable queue and restart recovery; a second Render worker would change
  hosting. See [operations/operations.md](operations/operations.md).
- **Per-tenant containers are cached with eviction.** Each worker keeps at most
  64 warmed tenant runtimes (`_MAX_WARM_TENANTS` in `app/container.py`) and drops
  the least recently used entry after that. Eviction releases retrieval objects,
  not durable conversation history.
- **The live instance has not moved to PostgreSQL.** See
  [operations/supabase-migration.md](operations/supabase-migration.md) and
  [operations/live-backup.md](operations/live-backup.md) before changing its storage.
- **Background workers stay off unless enabled.** `render.yaml` does not set
  `V7_CHANNEL_WORKER`, `V7_APPLICATION_WORKER`, `V7_AI_BUDGET_WORKER` or
  `V7_SYNC_WORKER`. Those loops run inside the existing web process; turning them
  on does not add a Render service, but they are left off until an operator
  enables them. Email, phone, application mail, AI-budget bookkeeping and
  scheduled store checks need the matching worker. Application decision and
  approval mail is sent in-request even when `V7_APPLICATION_WORKER` is off; the
  worker is still needed for retries, research and retention. See
  [operations/operations.md](operations/operations.md).

## Product scope

- **UK-shaped delivery logic.** Postcode parsing in `service/validators.py`,
  `service/router.py` and `service/message_handler.py` assumes UK postcodes, and prices
  default to GBP. Other regions work for everything except postcode-based delivery
  and nearest-branch answers.
- **`/catalog_webhook` writes the older `product_catalog` layout.** A signed import
  without a tenant query still updates the default `BUSINESS_KEY` tenant, so existing
  callers keep working. Other businesses can be targeted with `?tenant=` when the
  signature covers that tenant key. Prefer the console or `/api/v1/catalog/items`
  for day-to-day catalogue edits.
- **Store synchronisation is implemented, but untested against live stores.** The
  WooCommerce, Shopify and custom-feed connectors make real HTTPS requests to the
  authorised host. Automated tests use fake providers, not live shop credentials.
  Verify each connector against a real development store before offering it.
  Further limits (one item per product, no descriptions, no Excel, custom-feed
  URLs without query strings, website reading limited to page text with no
  technical proof of site ownership, products only) are listed
  in [reference/business-sync.md](reference/business-sync.md).
- **Staff takeover covers website chat and WhatsApp only.** Business and Scale owners,
  and staff they allow, reply from Conversations
  ([guide](guides/staff-takeover.md)). It does not cover email or the phone. Staff
  can send text only and cannot open a customer's voice message or attachment. V7
  can email the owner when a customer asks for a person, but does not alert staff. After a chat returns to the AI, a
  customer who is still waiting is answered when they next write. Sending through
  live Meta and Twilio accounts has been tested only with fake providers.
- **Chat and WhatsApp retention is not automatic.** Privacy-notice `retention_days`
  remains disclosure-only, matching the published wording that updating the notice
  does not schedule or delete records. Email and phone hub retention is separate.
  Owners can export or erase one customer's saved lead and conversation records.
- **Provider sign-in does not create accounts.** Google and Microsoft sign in an
  account that already exists and has linked the provider. A new user registers with
  email first. This is deliberate: it prevents takeover through a matching email and
  keeps manual business approval in the path.
- **Stripe is the only supported billing provider.**
- **Legacy `halal_certified` profile field.** Still accepted for existing tenants;
  new certifications belong in `certifications`.

## Code health

- **Type checking is a ratchet.** `mypy .` passes, but the modules listed under
  `[[tool.mypy.overrides]]` in `pyproject.toml` are skipped because they had errors
  when checking was enabled. Untyped function bodies are not checked.
- **Large modules.** `handlers/handler_v7.py`, `routes/admin_api_routes.py` and
  `frontend/src/lib/Console.svelte` each exceed 1,700 lines. Splitting them was
  deferred: they carry the most behaviour and the most tests.
- **Imports inside functions.** Several hundred exist, mostly to avoid import cycles
  between `service/` modules.
- **Environment variables are read where they are used.** Only core settings go
  through `app/config.py`. `env.example` is complete and enforced by a test.
- **Some console tests read source text.** Most files in `frontend/tests/` extract
  functions from `.svelte` files by pattern. Restructuring a component can fail them
  without a behaviour change.

## Console and public site (planned redesign)

- The console is English-only. Spanish, French and Arabic dictionaries cover only part of
  it, so the language picker is switched off (`consoleLanguageChoice` in
  `frontend/src/lib/i18n.ts`). The public site is English only too: the homepage language menu
  was removed in November 2026. The unused translation files and the "Remember my
  language" cookie option remain and can be deleted.
- The public site, console and widget use separate colour and type definitions.
- All languages ship in the initial console bundle.

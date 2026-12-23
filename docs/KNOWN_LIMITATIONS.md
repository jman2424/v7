# Known limitations and deferred work

Verified against the code in November 2026. Remove an entry when it is resolved.

## Deployment

- **One web worker.** Conversation memory, rate-limit buckets and the per-tenant
  container cache are held in process memory. Keep `WEB_CONCURRENCY=1` until these
  move to shared storage.
- **Per-tenant containers are cached without eviction.** Memory grows with the number
  of tenants that have received traffic since the last restart.
- **The live instance has not moved to PostgreSQL.** See
  [operations/supabase-migration.md](operations/supabase-migration.md) and
  [operations/live-backup.md](operations/live-backup.md) before changing its storage.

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
- **Store synchronisation is untested against live stores.** The WooCommerce, Shopify
  and custom-feed connectors pass simulated-provider tests only. Verify each against a
  real development store before offering it. Further limits (one item per product, no
  descriptions, no Excel, website reading limited to page text with no technical proof
  of site ownership, products only) are listed
  in [reference/business-sync.md](reference/business-sync.md).
- **Chat and WhatsApp retention is not automatic.** Privacy-notice `retention_days`
  remains disclosure-only, matching the published wording that updating the notice
  does not schedule or delete records. Email and phone hub retention is separate.
  Owners can export or erase one customer's saved lead and conversation records.
- **Provider sign-in does not create accounts.** Google and Microsoft sign in an
  account that already exists and has linked the provider. A new user registers with
  email first. This is deliberate: it prevents takeover through a matching email and
  keeps manual business approval in the path.
- **Stripe is the only supported billing provider.** `connectors/billing.py` contains
  an untested Paddle branch.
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

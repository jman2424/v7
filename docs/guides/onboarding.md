Tenant Onboarding Guide

Platform operators can create a clean tenant through `POST /admin/api/tenants`.
The endpoint creates a new folder with neutral starter data; it never copies another
company's catalog, delivery rules, branding, or allowed website origins.

Example request:

```json
{
  "key": "NORTHSTAR",
  "name": "Northstar Homewares"
}
```

The new tenant is intentionally not launch-ready: its starter catalogue is empty,
customer actions are disabled, and its widget has no allowed website origins. Complete the setup
before sharing the embed code.

## Configure the sales agent

### Prepare a first draft

1. In **Business profile**, save a public HTTPS website that you have permission to use.
2. Open **Data Sources & Sync** and select **Choose a price list**. Upload a CSV or JSON file of up to 180 items. A CSV with the headings `name,price,category` and a row such as `Initial consultation,45,Services` works. Category is optional.
3. Confirm permission for each source and select **Build first draft**. V7 reads up to six public pages once. It takes product prices from the file. Nothing goes live when the draft is built.
4. Review page text and prices, untick anything to leave out, then select **Apply selected changes** or **Discard all**. Existing product changes start unticked. Test a known price and a question that the site cannot answer before installing the widget.

Allow about 5 to 10 minutes to get to a draft with clean inputs. Budget 2 to 4 hours for the whole website launch and 1 to 3 weeks for WhatsApp if provider approval is still needed. These are planning estimates. Existing website connections can use the separate upload and refresh tools.

### Connect channels

Open **Channels** to see the next step for each channel. Save the website, international phone number and contact email in **Business profile** first if you want to reuse them.

- **Website chat** lets you add the suggested website to the allowed list. Check the exact domain, save the list, copy the widget code to your site and test it there. Approving the domain does not install the code.
- **WhatsApp** owners can choose Twilio and use an online WhatsApp sender. In the Twilio sender settings, set the incoming webhook to the address shown in V7 and choose HTTP POST. Enter the sender number with country code, the Account SID and the Auth Token. Confirm that V7 can answer and select **Verify and connect Twilio**. Send a test message from another number. Direct Meta setup remains assisted.
- **Phone** owners can paste the calls webhook into the voice number's incoming call settings in Twilio, choose HTTP POST, save and select **Verify and connect Twilio**. Review the answering mode, confirm privacy coverage, switch on calls and dial the number from a different phone. Changing the webhook redirects calls from any service already using that number. Plan the switch before editing Twilio.
- **Email** owners can enter a mailbox on a verified Resend domain with both sending and receiving enabled. Use a dedicated Resend API key with full access. Confirm webhook creation, then select **Verify and connect Resend**. Review privacy and reply settings before enabling handling. Send a test email from a different account and check Activity. To keep an existing mailbox, use a dedicated receiving subdomain and forward the support mail you want handled. V7 replies from the verified address.

These connections require an eligible plan, an active workspace and the provider’s own approval. V7 checks ownership with the provider. Use a dedicated provider account or Twilio subaccount to limit access. When linking the second Twilio channel, tick **Use my connected Twilio account** to reuse the credentials. Each number is checked separately. Provider charges can apply.

To disconnect, switch off email or phone handling in Settings, then select **Disconnect from V7** in Set up. Update the webhook in Twilio or remove it in Resend. Revoke any API key that is no longer used. Disconnecting from V7 does not cancel provider billing.

If both phone and WhatsApp are available and still need a number, an owner can select **Request both together**. One request appears on both pages. V7 checks the number and confirms costs before any changes.

The normal setup path is the SvelteKit owner console in `frontend/`. A business
owner can sign in to manage their own tenant's website widget, business profile,
branches and opening hours, catalogue, current offers, FAQs, delivery coverage,
fees, minimum orders, collection setting, delivery exceptions, and V7 sales
playbook. The playbook sets whether the tenant sells products, services, or
both; the primary sales goal; the business focus; optional qualification
questions; handoff wording; and reply tone. An offer can be limited to specific
catalogue references and given a start/end date; the agent only presents active
offers within that date range.
The console saves atomically, validates the tenant data, records an audit event,
and reloads the tenant runtime so new conversations use the updated knowledge.

Platform operators can select a tenant in the console; business owners are
restricted to the tenant bound to their account. The corresponding protected
endpoints are:

| Endpoint | Purpose |
| --- | --- |
| `GET/PUT /admin/api/widget` | Widget branding and approved website origins |
| `GET/PUT /admin/api/catalog` | Catalogue offerings, categories, prices, tags, and availability |
| `GET/PUT /admin/api/faq` | Sales FAQs and topic tags |
| `GET/PUT /admin/api/offers` | Current offers, customer-facing terms, codes, dates, and eligible product SKUs |
| `GET/PUT /admin/api/delivery` | Delivery zones or postcode prefixes, fees, and exceptions |
| `GET/PUT /admin/api/profile` | Business identity, contact paths, and certifications |
| `GET/PUT /admin/api/branches` | Branch addresses, coordinates, and daily opening hours |
| `GET/PUT /admin/api/agent-settings` | Grounded V7 tone, business focus, sales goal, qualification flow, and handoff wording |
| `GET /admin/api/website-knowledge`, `POST /admin/api/website-knowledge/import` | Import bounded public pages from the saved HTTPS business website |
| `GET/PUT /admin/api/sales-actions` | Enable consultation slots, quote requests, and callback requests |
| `GET /admin/api/action-requests` | Owner view of tenant customer requests and confirmed consultation slots |
| `PUT /admin/api/leads/<lead_id>` | Move a tenant lead through its sales status |

`catalog.json`, `faq.json`, and `delivery.json` remain useful for an audited
bulk import or controlled deployment change. The schemas accept both the
existing postcode-prefix delivery format and the zone format used by the owner
console.

Open **Test AI & widget** to name the assistant, set its chat title and welcome
message, add an assistant avatar and company logo URL, choose an accent colour,
and select one of seven widget styles. Company logos can use an HTTPS image URL
or an image path already hosted by V7. The appearance preview updates while you
edit; save the widget before checking the public chat or embed launcher. Save the
website URL in Business profile and import its public pages in Test AI & widget. The importer
fetches up to six HTTPS pages on the same host without redirects or private
network access. Import again after the website changes. General answers copied
from these pages are checked against the retrieved text; prices, stock, delivery,
and bookings continue to use structured business settings.

Enable customer next steps only when the business can fulfil them. Consultation
slots use timezone-aware times and are reserved once; the customer receives a
confirmation only after the form succeeds. A request without a slot, a quote
request, or a callback request requires staff follow-up. The system emails the
business owner about new leads, quote requests, callback requests, consultation
requests and requests for a human when mail is configured. Those emails are
best-effort: a failed send never blocks the customer conversation. Calendar
invitations are not sent.

## Validate setup

Run validation to catch schema or SKU issues:

python scripts/validate_catalog.py

This ensures your JSON files follow all required formats and contain valid data.

## Deploy tenant

Create the tenant through the console or `POST /admin/api/tenants`. Live tenant
data lives in the configured data directory or PostgreSQL, not in a git commit
of `business/NEW_TENANT`. After the tenant exists, configure it in the owner
console and keep durable storage and backups in place before launch.

## Test tenant

After deployment, test your bot via /chat_ui or WhatsApp:

Confirm product queries return correct results.

Check delivery fees match postcode rules.

Verify store info responses.

## Backups and snapshots

Nightly snapshots run automatically via scripts/snapshot_backup.py.
You can also trigger manual backups:

python scripts/snapshot_backup.py --tenant NEW_TENANT

To test restore behavior safely:

python scripts/restore_snapshot.py --dry-run

Summary

Every tenant has its own data folder, schema validation, and analytics link.
Once configured, it becomes immediately available to the AI for real-time responses — no code edits required.

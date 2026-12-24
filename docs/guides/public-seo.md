# Public search pages

The homepage, `/about` brand page and eight `/solutions/<slug>` pages describe V7's public product
capabilities. The allowlist and page copy live in `service/public_site_content.py`;
`routes/public_seo_routes.py` renders the pages and discovery files.

`/faqs` provides public buying answers about the official brand, supported business
models, model/token billing, prepaid credit, WhatsApp's separate costs and product
limitations. Its prices are rendered per request from the shared plan catalogue
and current VAT configuration. FAQ structured data mirrors the visible answers;
the page is linked from the homepage footer and included in the sitemap. This
helps make the facts accessible, but does not promise AI citations, rankings or
FAQ rich results. No customer testimonials, reviews or private contacts are used.

Canonical, social-preview and sitemap URLs use validated `BASE_URL`, never the
request Host or query parameters. Production should set this to the preferred
HTTPS origin (`https://vertex-seven.com` for the current deployment).

`/sitemap.xml` includes the homepage, `/about`, `/faqs`, the setup guide, pricing,
the allowlisted solution, resource and comparison pages, and the indexable legal
pages `/privacy`, `/terms`, `/cookies` and `/acceptable-use`. `/contact` stays out
because it is noindex. `/robots.txt` permits public content and static assets, and excludes
operational, account and chat paths. Those paths also receive `X-Robots-Tag:
noindex, nofollow`. These search directives supplement authentication; they are
not access controls. No tenant data is used to render public product content.

Submit the public sitemap from the business's verified Google Search Console
and Bing Webmaster Tools properties. Account ownership and any required DNS
verification must be completed in those services. Discovery files and structured
data do not guarantee indexing, rich results or ranking.

The homepage product schema describes Starter, Business and Scale monthly plans.
The shared `service/plan_catalog.py` supplies the website, checkout and dashboard
prices: £99, £199 and £349/month, with optional one-time assistance fees of
£100 on every plan. Each schema offer identifies its monthly billing unit,
matching the visible cards. `V7_VAT_REGISTERED` controls the tax wording and
calculation. With the current unregistered configuration, no VAT is added and
the displayed GBP price is the final price. If registration is enabled, the
catalogue's VAT rate and inclusive totals are displayed; final checkout remains
authoritative. Product and offer descriptions follow the same configuration.
The website agent is in every plan; Business adds email and WhatsApp; Scale adds experimental phone calling. Messages are limited by prepaid AI credit rather than a fixed cap. WhatsApp phone
numbers, number rental and provider messaging charges are not included.
AI credit is purchased separately, with no included monthly processing budget.
Prepaid packs provide £10, £25 or £50 of usable credit. The customer pays that
credit amount plus a separate card-processing fee. While unregistered, no VAT
is charged. VAT-inclusive charges apply only when registration is configured.
One GBP balance covers paid processing
across website and WhatsApp; it does not cover the WhatsApp provider's bill.
Insufficient prepaid credit pauses paid model calls with saved-knowledge fallback.
Website and WhatsApp capacity depends on the selected model and tokens consumed;
existing sessions can continue. AI calls can pause before credit is exhausted
if the next request cannot fit safely or its cost is unknown. The administrator
receives persisted in-app alerts in the subscription view and platform company
overview; no automatic extra charges are enabled. Basic/Advanced analytics and
Basic/Standard API are descriptive service levels in this rollout, not separate
permission scopes or promises of additional implemented tools. Existing role and
tenant permissions remain authoritative. No reviews or ratings are fabricated. Search engines
may display only part of this information or choose not to show a rich result.

## Public website language

The public website is served in English and no longer loads translation assets or
reads or writes the saved-language cookie. Workspace and customer chat language
behavior is separate.

## Optional public analytics

`GA4_MEASUREMENT_ID` configures the public GA4 web-stream identifier. It must
match `G-` followed by 6–20 uppercase letters or digits; missing or invalid values
disable analytics without preventing startup. The identifier is public, not a
credential. It is exposed only to the homepage and the eight allowlisted solution
pages. Account, console, API, chat, widget and tenant privacy pages receive no
analytics configuration and retain their original Content Security Policy.

Analytics uses a separate explicit opt-in. Existing language-only
`v7_preferences=all` cookies never grant analytics consent. Before opt-in, after
refusal, or after consent expires, Google tags and requests stay blocked by the
public loader. Use basic consent mode; advanced mode sends cookieless measurements
while consent is denied and is outside this implementation's scope. Withdrawal
stops later analytics events and clears analytics cookies without removing sign-in
or security cookies. Visitors can change their choice using Cookie preferences.

Collect only public page views with a safe public URL and referrer: omit query
strings and fragments, and never send account identifiers, form values, customer
messages or tenant information. Disable enhanced measurement, automatic extra
events, Google Signals, advertising features and ads personalization in the GA4
property. The operator selects and verifies the provider retention setting; the
intended event-data retention is two months. Cookie/privacy notices must describe
this optional processing and the actual selected retention setting. Controller
name, contact and lawful-basis settings remain business-supplied; do not invent
them from provider login details.

For configured public HTML only, CSP permits the Google tag script origin and
the exact tag/collection connection origins: `https://www.googletagmanager.com`,
`https://www.google-analytics.com` and `https://region1.google-analytics.com`.
No script `unsafe-inline`, `unsafe-eval`, wildcard or advertising origins are
added. See Google's [consent mode overview](https://developers.google.com/tag-platform/security/concepts/consent-mode)
and [CSP guidance](https://developers.google.com/tag-platform/security/guides/csp).

Relevant checks:

```sh
python -m pytest tests/test_public_analytics.py tests/test_public_seo.py tests/test_owner_console.py tests/test_platform_security.py::test_public_homepage_does_not_expose_business_data -q
```

The `/about` page uses public brand facts from `service/public_brand_content.py`,
including the online-only UK service model, product setup, limitations and prices.
It does not use tenant records or provider login details. It deliberately receives
no Analytics configuration; existing tracking remains limited to the original
nine marketing pages. The homepage title and social titles include Vertex Seven
to distinguish V7 Agents from unrelated products with similar names.


The public `/guides/getting-started` page supplies a setup checklist and clearly fictional retail, service and branch demonstrations. Owner-facing website install guides for WordPress, Shopify, Wix and Squarespace are published under `/guides/install-website-chat` and the matching platform pages. These pages use the existing public page template and are linked from public footers and the setup guide. The sitemap includes those install guides with the other public pages. They add no customer claims or Analytics scope.

The FAQ, setup guide and website/sales solution pages explain bounded website
imports, approved destinations, enabled enquiry forms and follow-up testing.
They distinguish a suggested next step from a submitted request, purchase or
confirmed appointment. Public product pages link directly to the existing demo
enquiry section and setup guide, without requiring a visitor to sign in first.
Their `BreadcrumbList` JSON-LD mirrors the visible navigation and uses the same
configured origin as each canonical URL. No translated URL alternatives,
physical-office claims, ratings or customer results are invented.

The homepage now offers a demo enquiry via the business email address, using a mailto link. It opens the visitor's email app and does not claim that an enquiry has been sent or create a server-side lead. Inbox delivery still requires an end-to-end mailbox test.

## Search result favicon

Public pages include `platform_favicons.html`, using stable square PNG assets at
96 and 192 pixels, a scalable SVG companion, an Apple touch icon and
`/favicon.ico`. The root ICO route serves the fixed platform asset and does not
read tenant files. Businesses' configured chat favicons retain precedence.
These icons are derived from the supplied `vertex-seven-clean.svg`; avoid a
wordmark at favicon size. Public icons stay crawlable under `/robots.txt`.

The live `http://www.vertex-seven.com`, `https://www.vertex-seven.com` and
`http://vertex-seven.com` origins already redirect to `https://vertex-seven.com`;
the favicon update does not change host validation or origin restrictions.
Google treats each hostname as a separate site for favicon selection. An old
`http://www` search result can retain its earlier icon until recrawled. Request
homepage indexing after publishing, then allow Google to process the change;
appearance is not guaranteed. See Google's
[favicon guidance](https://developers.google.com/search/docs/appearance/favicon-in-search).

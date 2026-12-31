# Vertex Seven — 90-Day FLOW SEO & GEO Growth Plan

*Framework attribution: FLOW (Find → Leverage → Optimize → Win) by Daniel Agrici, CC BY 4.0 (github.com/AgriciDaniel/flow).*

All recommendations below are grounded strictly in verified Vertex Seven (`V7 Agents`) product capabilities and live `service/plan_catalog.py` GBP pricing (Starter £79/mo with website chat and WhatsApp, Business £179/mo adding email, Scale £329/mo adding experimental phone; included monthly AI credit; optional £100 setup assistance; extra prepaid AI credit in £10/£25/£50 packs). No customer counts, testimonials, ratings, or unverified claims are assumed.

---

## Missing Real Business Inputs (Owner Action Required — Never Fabricate)

Before expanding entity signals or trust blocks further, supply real verified values where applicable:

1. **Legal / Entity details:** Official legal entity name, Companies House number, and registered office (`V7_PUBLIC_BUSINESS_ADDRESS`), plus ICO registration number if applicable.
2. **VAT registration status:** Keep `V7_VAT_REGISTERED=false` until VAT-registered; flip to `true` only once registered with a real VAT number.
3. **Security inbox:** Confirm `security@vertex-seven.com` routes to a monitored inbox (referenced in `/.well-known/security.txt`).
4. **AI training preference:** Decide whether `Content-Signal` should remain `search=yes, ai-input=yes` (neutral on training) or explicitly add `ai-train=no` / `ai-train=yes`.
5. **Social & third-party entity profiles:** Only Instagram and TikTok are verified today; verify LinkedIn Company Page, YouTube channel, and G2/Capterra/Trustpilot listings before adding them to `Organization.sameAs`.
6. **Consented customer proof:** Collect real written/consented UK SMB case studies or testimonials before adding any review or case-study section.
7. **Cloudflare edge polish:** Add a single Cloudflare Redirect Rule for `http://www.vertex-seven.com/*` → `https://vertex-seven.com/$1` (eliminating the 2-hop redirect), and decide whether to enable HSTS `includeSubDomains` once all subdomains are HTTPS-only.
8. **Search console & IndexNow verification:** Verify `https://vertex-seven.com` in Google Search Console and Bing Webmaster Tools, set `INDEXNOW_KEY` in Render env vars (`V7_INDEXNOW_KEY` is accepted for compatibility; there is no default), and run `python scripts/submit_indexnow.py --base-url https://vertex-seven.com` after each public content deploy.

---

## Days 0–14 — Find (Baseline, Crawl Verification & Intent Mapping)

- **Deploy & verify live endpoints:** Deploy `main` on Render and verify live `200` on `/llms.txt`, `/llms-full.txt`, `/.well-known/security.txt`, `/sitemap.xml` (22 URLs with `<lastmod>`), `/robots.txt` (AI bots + `Content-Signal`), `/compare/*`, `301` trailing-slash redirects, `404.html`, `font/woff2` MIME type, and `Cache-Control: public, immutable` without `Set-Cookie` on `/static/*`.
- **Submit & verify search consoles:** Submit `https://vertex-seven.com/sitemap.xml` in Google Search Console and Bing Webmaster Tools, and run `scripts/submit_indexnow.py` to ping IndexNow.
- **Capture real field/lab baselines:** Run PageSpeed Insights (mobile + desktop) on `/`, `/pricing`, `/solutions/website-chatbot`, and `/compare/v7-vs-live-chat`; record Lighthouse Agentic Browsing score and baseline GA4/application funnel conversion rates.
- **Map 5 core UK buyer intent clusters:**
  1. Website chatbot built on business data (`/solutions/website-chatbot`, `/solutions/branded-website-chat-widget`)
  2. Transparent GBP pricing & prepaid AI credit (`/pricing`, `/ai-usage-pricing`)
  3. Business WhatsApp AI agent (new dedicated solution page gap for Days 46–75)
  4. Experimental AI phone receptionist for UK SMBs (new dedicated solution page gap for Days 46–75)
  5. Architectural buying comparisons (`/compare/v7-vs-live-chat`, `/compare/v7-vs-generic-chatbots`, `/compare/v7-vs-contact-forms`)

---

## Days 15–45 — Leverage (Entity Authority & Original Visual Proof)

- **Expand verified entity footprint:** Launch and verify official Vertex Seven LinkedIn Company Page and YouTube channel, then add verified URLs to `Organization.sameAs`.
- **Publish 3–5 real product screen recordings:** Short, honest walkthroughs of (1) adding the widget snippet & testing dark/light theme, (2) configuring prepaid AI credit & spending pause, and (3) setting up Business WhatsApp + reviewing lead handoffs. Embed with explicit dimensions and transcripts.
- **Claim free UK SaaS & software profiles:** Create accurate, consistent NAP/entity listings on relevant free directories (using exact `Vertex Seven` / `V7 Agents` naming and current GBP pricing).
- **Transparent UK SMB community engagement:** Answer real business-owner questions about website enquiry capture, WhatsApp business numbers, and predictable AI costs (e.g., UK trades/service forums) linking to `/guides/choosing-a-website-chatbot` only where genuinely useful.
- **First consented customer stories:** Request permission from early live businesses to publish factual before/after workflow notes (never fabricate metrics).

---

## Days 46–75 — Optimize (High-Intent Content Expansion & Conversion UX)

- **Ship 2 high-intent channel solution pages:**
  - `/solutions/whatsapp-business-chatbot` (covering WhatsApp on every plan from Starter £79/mo, Meta/Twilio number requirement, shared AI credit, and handoff boundaries)
  - `/solutions/ai-phone-receptionist` (clearly marked Experimental on Scale £329/mo, covering business number requirement, callback capture, and honest boundaries)
- **Interactive client-side GBP cost estimator:** Add a lightweight, zero-dependency estimator on `/pricing` / `/ai-usage-pricing` computed directly from `plan_catalog.py` + `ai_budget_rates.py` (showing monthly plan + optional £100 setup + £10/£25/£50 credit pack, respecting `V7_VAT_REGISTERED`).
- **FAQ & GEO expansion from real queries:** Add new Q&As to `service/public_faq_content.py` sourced directly from actual `/contact` enquiries and live widget demo questions; keep every page's `quick_answer` block tight and current.
- **Re-verify Core Web Vitals:** Confirm Cloudflare edge caching is hitting `CF-Cache-Status: HIT` on `/static/*` and verify LCP < 2.0s, INP < 100ms, CLS < 0.02 across mobile and desktop.

---

## Days 76–90 — Win (Dual-Surface Measurement & Conversion Compounding)

- **Monthly dual-surface scorecard:** Track (1) Google Search impressions/clicks/positions for the 5 UK intent clusters, (2) live citation checks across Google AI Overviews, ChatGPT Search, Perplexity, and Bing Copilot for branded and category prompts, and (3) application-to-approved-to-paid conversion rate by landing page.
- **BOFU CTA optimization:** Compare conversion rates between direct `/console/?apply=1` applications vs. prefilled `/contact?topic=...&plan=...` demo enquiries across `/pricing`, `/solutions/*`, and `/compare/*`.
- **Quarterly hygiene & freshness audit:** Refresh verified content review dates when product/pricing changes, re-run the automated HTML/schema/link audit and `scripts/submit_indexnow.py`, and prune or consolidate any low-performing pages rather than adding thin content.

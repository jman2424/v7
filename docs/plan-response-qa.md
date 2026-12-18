# Plan-response QA runbook

How to check that a buyer who wants to **see or compare plans** gets the plan
overview, and a buyer who wants to **apply or buy** gets the application page.
This applies to the platform's own workspace (the internal business). Use it
before releasing any change to plan answers, destinations or channel wording.
Line numbers refer to the checkout this was written against; search by symbol
if they have moved.

Do not copy prices, limits or channel lists into tests or this page. Read them
from the catalogue at check time (see Sources). Use fictional details and the
owner Test Assistant only. No real WhatsApp send is needed or allowed.

## Sources of truth

| Fact | Where it lives |
| --- | --- |
| Plan prices, limits, channels, `purchasable` | `service/plan_catalog.py` (`PLANS`, `public_plans()`) |
| Plan wording given to the model | `public_plan_context` in `service/platform_offer_knowledge.py` |
| Destination ids, labels and URLs | `public_destinations` in `service/platform_offer_knowledge.py`; the duplicate map in `handlers/handler_v7.py` (`destination_urls`) |
| Short plan, link and apply routing | `short_buyer_answer` in `service/buyer_scope.py` |
| Longer plan, fit and pricing answers | `automatic_buyer_response`, `automatic_plan_answer` in `service/platform_offer_knowledge.py` |
| Post-model correction of plan claims | `enforce_platform_reply` in `service/platform_offer_knowledge.py` |
| WhatsApp-only link gating | `handlers/handler_v7.py` (search `channel == 'whatsapp' and target_dest_id == 'platform_plans'`) |
| Email routing of short answers | `service/channel_worker.py` (search `target != 'platform_apply'`) |
| Existing journey tests | `tests/test_whatsapp_buyer_journey.py`, `tests/test_platform_agent_rules.py` |

## Two different destinations

| Buyer intent | Destination id | Page | Reply must |
| --- | --- | --- | --- |
| See, compare or price plans | `platform_plans` | `/#pricing` (section `id="pricing"` in `dashboard/templates/home.html`) | answer from the catalogue; link only when asked on WhatsApp |
| Apply, buy, subscribe, sign up | `platform_apply` | `/console/?apply=1` | say applying takes no payment and a plan is chosen after approval (`application_vs_payment` in `public_plan_context`) |
| Already approved, change plan | `platform_plan_<id>` or `platform_subscription` | `/console/subscription` (sign-in) | never offered to new buyers; `enforce_platform_reply` rewrites it to apply |
| Cannot help or no plan open | `platform_contact` | `/contact` | no application or checkout link |

Applying is not payment and not plan selection. A reply that answers a
comparison with "Apply for free first" has the wrong destination even if every
fact in it is right.

## Known gap this runbook protects

In `service/buyer_scope.py` (`short_buyer_answer`, the branch for
`link`, `url`, `buy`, `get`, `subscribe`, `join` and `apply`), a short message
about plans returns `platform_apply`. The one exception is a link request that
also says `pricing` or `prices`, which returns `platform_plans`. So
"send me the plans link" or "can I get the plans?" can produce an application
link for someone who only wants to look. The same branch uses topic only, not
the earlier intent, for follow-ups. Until that branch separates viewing from
applying, record each of the cases below as pass or fail and do not release a
change that regresses a passing case. The existing buy and apply journeys
(`tests/test_whatsapp_buyer_journey.py`, the apply, "where do I buy it?" and
"send me the link again" cases) are correct and must keep passing.

## Question set

Run each in a fresh session unless it says follow-up. Record the reply text,
the destination id (`facts.destination` on web, or the single URL on WhatsApp)
and the outcome.

| # | Buyer says | Expected destination | Expected text |
| --- | --- | --- | --- |
| 1 | show me the plans | none on WhatsApp, `platform_plans` button on web | catalogue plans only; no setup or AI credit unless asked |
| 2 | send me the link to the plans | `platform_plans` | plan overview link, not application wording |
| 3 | can I compare the plans? | `platform_plans` or none | comparison from the catalogue |
| 4 | how do I sign up? | `platform_apply` | application, no payment, choose plan after approval |
| 5 | where do I buy it? (after 1) | `platform_apply` | same as 4 |
| 6 | link (after 1, no other words) | follows the last intent; if unclear, ask which page | no guess |
| 7 | send the link again (after 4) | `platform_apply`, same single URL | no duplicate URL |
| 8 | what is included in each? (after 1) | none | each open plan, no link |
| 9 | credit then "send the link" | `platform_credit_terms` | not plans or apply |
| 10 | setup fee then "link" | `platform_contact` | not plans or apply |
| 11 | I want a closed plan (see below) | none | says it is not open; no apply or checkout link for it |

## Unavailable plan

Do not edit the catalogue in a shared environment. In a test, set one plan's
`purchasable` to false on a copy, as `test_correction_does_not_mix_assistance_credit_or_old_plan`
does with `monkeypatch`. Then check:

1. The short plan answers (`short_buyer_answer`) leave that plan out and say it
   is "not open for new subscriptions" if named.
2. The longer comparison (`automatic_plan_answer`) shows it only as
   "Coming soon". Record a difference between the two as a defect: a buyer
   should not get different availability depending on phrasing.
3. No checkout destination exists for it (`public_destinations` skips
   non-purchasable plans).
4. `enforce_platform_reply` has a fixed sentence naming every plan as open
   (search `are open. ` near `_STALE_PLATFORM_CLAIMS` in `enforce_platform_reply`). Confirm it is not reachable with a closed
   plan, or log it as a defect.

## Follow-ups

Short answers read the last three user turns for topic and the single
previous turn for names (`short_buyer_answer`). The long path reads up to six
history rows (`_recent_buyer_questions`). For each case run: plan question,
unrelated question, then "send the link". Expect either a clarifying question
or the destination for the most recent topic, never the oldest one. Also run a
correction ("monthly, not setup") and confirm setup and credit text disappear.

## Channel parity

Ask cases 1, 2, 4 and 5 on web chat, then in the owner WhatsApp preview, then
email preview. The facts and destination id should agree. Documented
differences, which are not defects: WhatsApp omits the plans link unless the
buyer asks for a link, page, url, site or website; web adds a plans button on
price answers. Email accepts only `platform_apply` from short answers
(`service/channel_worker.py`); any other target falls through to the longer
path. Record any other difference.

## WhatsApp preview checklist (no real sends)

The owner preview is `preview_turn` in `service/channel_controls.py`, reached
from `routes/admin_api_routes.py`. See `docs/channel-quality-controls.md` for
what it does and does not isolate.

- [ ] Sign in as the business owner on a staging or local environment with
      fixture credentials. Open Channels and use **Test Assistant** for
      WhatsApp. Do not use a real customer number.
- [ ] Confirm the response is marked preview only and shows a trace. Nothing
      is sent to Meta or Twilio.
- [ ] Run the question set. Each reply starts with the AI disclosure
      (`service/ai_disclosure.py`) and contains at most one URL.
- [ ] Read the outcome label: `link` means a URL is present, `answer` means
      none, `handoff` means a team request.
- [ ] Check the URL host matches the configured `BASE_URL`. A non-public or
      local origin yields no link by design (`public_destinations` returns an
      empty list).
- [ ] Turn the application intake off for the test tenant and confirm the
      reply says applications are closed and gives no link.
- [ ] Disable the `platform_apply` destination and confirm the reply asks the
      team for the page and gives no link.
- [ ] Run a second tenant and confirm none of the first tenant's plans,
      destinations or history appear.

Preview limit: `preview_turn` calls the handler with `channel='test'`, not
`'whatsapp'`. The WhatsApp-only gate in `handlers/handler_v7.py` therefore
does not run in the preview, and preview cannot show whether a plans link
would be suppressed on a real WhatsApp message. Cover that gate with the
signed-webhook journey tests, which post a fixture Meta payload and capture
the outbound body instead of sending it:

```sh
python -m pytest -o addopts= -q tests/test_whatsapp_buyer_journey.py tests/test_platform_agent_rules.py
```

Also confirm the destination-map check is not skipped: if the URL maps in
`handlers/handler_v7.py`, `service/platform_offer_knowledge.py` and
`enforce_platform_reply` disagree about a destination, record it.

## Release acceptance

1. View intents (cases 1-3, 8) never produce an application URL.
2. Apply and buy intents (4, 5, 7) produce exactly one application URL and the
   no-payment wording.
3. Follow-ups (6, 9, 10) follow the latest intent or ask; no stale topic.
4. A closed plan is never offered, priced as available or linked.
5. Web, WhatsApp preview and email agree on facts and destination id, apart
   from the documented differences.
6. Closed intake and a disabled apply destination produce no link.
7. No price, limit or availability appears in a reply that differs from the
   catalogue at check time.
8. `ruff check .` and the pytest command above pass. If routes or modules
   changed, regenerate `docs/reference/http-routes.md` and
   `docs/reference/module-index.md` (see `docs/ARCHITECTURE.md`).

Report what you ran and what you skipped. A preview is not delivery: do not
describe a preview pass as proof that a WhatsApp message arrived.

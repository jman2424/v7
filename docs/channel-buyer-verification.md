# Buyer journey verification · 17 December 2026

Branch `fix/whatsapp-buyer-journey` started at origin/main `4673032`.
Render showed `3d634f8` at inspection. No release was performed. The existing
voice recovery branch remains separate. The tests below used synthetic data.

## Reproduction

The signed Meta webhook found the correct tenant and session. Membership
misspellings and short corrections fell through the public plan matcher into
retail search. The example retail fixture offered poultry, lamb and beef for
each of the first two questions. This reproduces the wrong routing, not the
exact text of a historical production response. PR 39's explicit signup
phrases already worked with a public base URL and enabled application
destination. The earlier missing link could not be reproduced in that setup.
The pronoun follow-up did fail. Drafting, link rendering, provider acceptance
and device delivery are separate events.

After the change, the outbound Meta text body contains the AI disclosure
followed by the following answers, abbreviated here. Prices are the fixture
and inspected catalogue values, not fixed strings in the routing logic.

| Customer | Result |
| --- | --- |
| what are the meberhips | Starter £79, Business £179, Scale £329 per month. |
| monthly subscriptions | The same three monthly prices, without setup or credits. |
| what's included in each? | WhatsApp on every plan; email from Business; experimental phone on Scale. Starter has one location, two staff and basic analytics. Business has five locations, five staff and advanced analytics. Scale has 15 locations, 15 staff and advanced analytics. |
| where do I buy it? | Apply for free first. After approval, sign in and choose a plan in Subscription. [Apply for V7](https://vertex-seven.com/console/?apply=1) |
| send me the link again | The same single application URL. |

The [public application policy](https://vertex-seven.com/business-applications/policy)
and application page were reachable at inspection. Availability can change.
A second fictional business answered £31 monthly, four classes and its own
signup link using the same sender. Five held-out public pricing phrases
passed all four criteria (intent, correct facts, no unnecessary link, at most
180 characters). This is a small deterministic set, not a model quality estimate.

Email used to return a review receipt for a public setup question. It now
answers that assistance is optional and costs £100 once. A monthly correction
overrides quoted setup text. A combined inclusions and purchase question gets
plan details and one application link in text and escaped HTML on the same
[Resend thread](https://resend.com/docs/api-reference/inboxes/reply-thread-email).
Manual mode, automated senders, sensitive requests and thread holds retain
their gates. See [assistant identity](channel-activity.md#assistant-identity)
for owner settings and the provider boundary.

Phone previously sent some routine enquiries to message review. Eligible
monthly questions now produce spoken catalogue prices directly. Review-first
mode still takes messages. Native Gather listens during ordinary answers,
while the disclosure is separate. The English disclosure requests 110% pace
and normal speech 120%. A Windows Zira desktop sample downsampled to 8 kHz
lasted 4.65 seconds for the disclosure alone. It was intelligible with a pause
between sentences. This is not the live Polly voice. UK recognition tests
supply transcripts, names and confidence values, not microphone audio.

## Local measurements

All durations are milliseconds, with mocked external transport. A first
membership turn went from 1088 to 795 and the correction from 711 to 591.
The first corrected turn logged 77 inbound, 469 generation including context,
30 draft persistence and 23 send processing. These phases exclude other
request overhead. The public fast path skips model generation. Email went
from 1352 for a review receipt to 721 for a direct answer. Three email turns
used 116–153 for intake, 314–649 for the first worker including retrieval,
and 169–193 for the send worker. Workers were invoked immediately, so this
does not estimate live queue delay.

Five mixed batches ran two calls alongside one widget and one WhatsApp turn.
The baseline already included messaging changes and preceded voice recovery.
Values show median / maximum. These small runs cannot establish a reliable
p95 or a performance guarantee.

| Channel | Before voice changes | After voice and route changes |
| --- | --- | --- |
| Phone, 10 | 329.5 / 415 | 294.5 / 336 |
| Widget, 5 | 700 / 892 | 614 / 742 |
| WhatsApp, 5 | 899 / 994 | 756 / 849 |

Twelve standalone pricing turns produced TwiML in 135.2 median and 262.7
maximum with zero model worker calls. End of speech, transcription, network
latency, real provider acceptance, playback and delivery receipts remain
unmeasured.

## Verify after separate release approval

1. From an unlisted, controlled WhatsApp number send the four turns above.
   Check exactly one answer per turn, current availability, one working
   application link on request and the provider delivery receipt. Inspect
   redacted correlation IDs for ingress, routing, draft, send and delivery.
   No inbound event means the app cannot establish a send failure. An accepted
   send with no receipt is unconfirmed delivery.
2. Reply to the same test email thread with a quoted older topic. Inspect
   plain text and HTML, subject and threading. Confirm private requests
   remain held for review.
3. On an authorised UK call check the disclosure, press zero, interrupt an
   answer with speech and try background noise. Measure end of speech to
   first audible reply. Check for one clarification and no stale playback.
   Verify review-first and automatic modes separately.

## Reproduction commands

Run from the repository root with project dependencies installed. Providers
are stubbed in these tests. The groups overlap.

```sh
python -m pytest -o addopts= -qs --tb=short tests/test_whatsapp_buyer_journey.py tests/test_whatsapp_webhook.py tests/test_whatsapp_security.py tests/test_whatsapp_security_followup.py tests/test_whatsapp_audio.py tests/test_v7_buyer_demo_quality.py tests/test_platform_agent_rules.py tests/test_architecture_protection_journeys.py tests/test_channel_intelligence.py tests/test_buyer_email.py tests/test_widget_branding_palette.py
python -m pytest -o addopts= -qs --tb=short tests/test_buyer_concurrency.py tests/test_voice_turns.py tests/test_phone_channel_flow.py tests/test_channel_improvements.py tests/test_call_handover.py tests/test_team_handoff.py tests/test_ai_disclosures.py tests/test_channel_evidence.py tests/test_business_channel_providers.py tests/test_architecture_protection_journeys.py tests/test_channel_intelligence.py tests/test_service_controls.py tests/test_unpaid_business.py tests/test_slice2_latency_optimizations.py tests/test_reference_docs.py
python -m pytest -o addopts= -qs --tb=short tests/test_business_channel_providers.py tests/test_channel_routes.py tests/test_storage_repository_cache.py tests/test_buyer_concurrency.py tests/test_voice_turns.py tests/test_phone_channel_flow.py tests/test_buyer_email.py
python -m pytest -o addopts= -q --tb=short tests/test_whatsapp_buyer_journey.py tests/test_ai_disclosures.py tests/test_v7_buyer_demo_quality.py tests/test_platform_agent_rules.py tests/test_buyer_email.py
python -m ruff check .
python -m mypy .
cd frontend
npm run check
npm test
V7_CONSOLE_BASE_PATH=/console npm run build
```

The initial broad phone run exposed a cold-cache local route lookup using
the admin listing. Commit 648decc brought in the existing local-only fix.
The provider, route, storage and voice rerun passed 83 tests. PostgreSQL
discovery remains unchanged.

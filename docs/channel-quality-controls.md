# Channel quality checks

V7 uses one tenant snapshot of the catalogue, FAQ, business profile, services,
locations, offers, website evidence and destinations. A new turn checks document
versions. The public V7 plan catalogue remains authoritative for the marketing
workspace. A model cannot register a destination. Exact routine owner answers
precede imported passages. Import diagnostics show the configured source and
last fetch, flag partial imports and recommend refreshing after 30 days. This
does not establish that a remote page still exists.

## Owner workflow

Open Channels as the business owner. Overview shows the state and next step of
every channel, with one tester for all of them. Each channel page also has a
Test tab. Have a conversation tests one channel at a time; Run a quick check
sends the chosen questions to several channels and shows each reply, its time
and outcome. Good and Needs fixing are notes for that check and are not saved.
One check is limited to 20 messages. Use fictional details.
The signed test session is isolated from the live CRM, message queues and
provider sends. Model usage can apply. A trace identifies a preview only.
The displayed version identifies the checked public snapshot, not proof that
every document contributed. Email assumes a single eligible sender for the
simulation. Live threading, recipients, approvals and holds still apply.

The local channel switch does not change provider registration, credentials
or the account's entitlement. Turning it on only removes this local block.
Already submitted sends cannot be recalled. Queued work found while disconnected
requires review. An existing website iframe can remain visible until reload
or another request. The backend denies chat and transcription while paused.
Temporary mode publishes only a separately entered public contact. Shut down
returns an inert embed. Re-enable without reinstalling.

Automatic UK-English calls with callback requests enabled can confirm a number
and correct a supplied name or postcode. Pending details expire after at most
three minutes. Only the signed step reference travels in the URL. A positive
confirmation must produce both a durable review job and a verified lead row
before acknowledgement. The lead key derives from the unique operation.
A saved request never means someone called back. Voice uses native Twilio
Gather. There is no media stream, so stream mark and clear events are inapplicable.

## Offline and staging checks

Run the following on a clean test environment with fixture credentials only.

```sh
python -m pytest -o addopts= -qs tests/test_channel_controls.py tests/test_voice_turns.py tests/test_whatsapp_buyer_journey.py tests/test_buyer_email.py tests/test_buyer_concurrency.py
```

For an optional offline speech check, use Python 3.11 with PocketSphinx 5.0.4
in a separate environment. Generate eight local mono 16-bit WAV files named
quality-0.wav through quality-7.wav in a scratch folder. Use the six PHRASES
in tools/offline_voice_fixture.py followed by the disclosure and a spoken price.
Run `python tools/offline_voice_fixture.py SCRATCH`. Set
`V7_SYNTHETIC_VOICE_FIXTURE` to SCRATCH/fixture-transcripts.json for the
test run. Keep recordings and recognizer dependencies out of deployment.
The six-phrase grammar is a pipeline check, not a measure of UK dictation
accuracy. Score a task successful only if the right facts, next step and
tenant survive rendering, with no duplicate or unsupported action.

On staging verify two businesses, fresh and stale browser tabs at mobile width,
direct link clicks, paused and resumed traffic, approval holds and correction
during speech. Separate queue, ASR, retrieval, model, TTS, network and playback
timestamps. For each channel divide metered variable cost by successful tasks.
Only actual audio can measure the time from speech end to a useful audible reply.
Do not treat a provider acceptance as delivery.

## Recovery

OpenAI API 429 billing codes are classified by service/ai_provider_funding.py.
The provider credit balance and usage limit are separate from V7's per-business
wallet. Check the project associated with the deployed credentials before
changing spend. After recovery an eligible request can probe after the
cooldown. Do not disable tenant controls to test recovery.

No schema or provider migration is required. Before rolling back, block any
intentionally disconnected channels with the existing service controls.
Older builds will ignore the new switch documents. Preserve lead history
and review pending jobs. Revert the release merge through normal CI.

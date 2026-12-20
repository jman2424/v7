# Synthetic channel evidence

Baseline a33b625, marketing EXAMPLE, web handler / mocked signed Meta webhook / phone worker transcript.
Comparison gave detailed web prices and WhatsApp pricing link, phone routine. After comparison and
"What about Business?" or "Business please", both detail continuations lost scope on all three
(web retail, WhatsApp clarification or retail, phone non-routine). Purchase and resend after the
first continuation asked which page on all three. Apply -> compare -> Starter -> inclusion -> apply
kept the correct topics. After setup, "Back to Business, what does it include?" failed across all three.

## Phone pacing protocol (prepared only)

In routes/business_channel_routes.py the opening disclosure precedes Gather. The phone_call
recognizer uses automatic speech endpointing and a six-second input timeout. The transcript
webhook queues a job. service/channel_worker.py records processing and completion. The
route waits inline (default 1800 ms, zero in tests), then polls via one-second pauses for
the first three polls and two seconds thereafter, bounded by the 22-second job window.
playback_requested measures job creation to TwiML preparation. None of these signals
measures caller speech end, recognition delay, audible playback or successful barge-in.

For a separately authorized staging run use an isolated synthetic tenant and a closed media
loop with no outbound routes, real numbers, customer traffic or external side effects.
Replay fixed synthetic speech clips on one track and capture returned PCM on another using
the same sample clock. Mark the last voiced input sample (exclude trailing pad) and first
audible answer sample (exclude prompts, hold audio and echo). Use a calibrated speech
threshold sustained for 30 ms, backdate to onset and audit ambiguous boundaries manually.
Join by random run/turn ID to queue, worker and playback events. Keep only synthetic timings.

Run at least 100 turns per scenario and version, alternating builds, separating cold/warm,
inline/polled, clarification and normal answers. Inject a correction 250 and 750 ms into
playback in separate trials. Measure interruption onset to old audio stopping, count
ignored corrections and overlapping or stale responses, and score the corrected intent.
For each cohort sort valid milliseconds (1000 * sample difference / sample rate), report
n, p50 and p95 at one-based ceil(p*n), plus missing audio, timeout, fallback and missed
interruption counts over all attempts. Never substitute zero for missing events. A mocked
loop validates the scoring only. Provider audio latency remains unknown.

## Replay and interpretation

Run python -m pytest tests/test_channel_plan_focus.py tests/test_phone_callback_inline_number.py
tests/test_phone_channel_flow.py together (one command). The plan tests reuse agent_eval.check_turn
for text facts only. They exercise the web handler comparison as a reference, actual signed inbound
Meta fixtures with a fake outbound transport, and the phone worker with transcript strings.
The worker routine flag is eligibility, not proof that audio played.

After the change both failed detail continuations retain Business on WhatsApp and phone.
The purchase and resend return one application URL on WhatsApp and approval guidance on phone.
A third wording was added after baseline and has no before score. Explicit comparison replaces
purchase intent, Starter replaces Business, setup interrupts selection and a new named detail
question returns to Business. The longer "Back to Business" wording remains outside the simple
request grammar. Web and email keep their previous paths. No cross-channel identity is inferred.
The selection lasts only within configured session history. No customer history is copied elsewhere.

Callback coverage includes corrected readback, no enqueue before confirmation, idempotent save,
and a missing lead after enqueue. In the last case the queue record can exist but the caller
hears verification failure. The existing oversized-transcript case checks the unsaved handoff path.

# Delivery preferences and retry rollout

## Before release

1. Back up the target database. Rehearse the migration chain and restricted-role tests in an isolated database. Confirm that the existing channel activity migration (20261214090000) is present. If a preview delivery schema exists, compare it first and stop on a name or policy conflict.
2. Apply 20261219090000_channel_delivery.sql through the normal migration pipeline. It adds two private tables with forced tenant row-level security. No timeline migration is required. SQLite creates the equivalent tables locally.
3. Drain the old workers and webhook handlers before switching to the new revision. Avoid mixed versions. Older consumers do not understand dispatch checkpoints or contact holds. Keep the existing provider accounts and routing. Confirm the relevant signed complaint, bounce and suppression events are already forwarded.
4. Test STOP, blocked question, START, normal question and replay with controlled fixtures. Verify that a signed email complaint suppresses only the contact bound to that outgoing provider ID. New provider bindings start with this release. Historical sends and opt-outs are not backfilled.

## Operations

- WhatsApp STOP and START are silent. When provider timestamps tie, STOP wins. A Meta retry requires redelivery of the webhook. Definite transient failures reuse the prepared reply, up to three attempts. Ambiguous sends are held without another POST. Check provider records before any manual action. Twilio may receive the same cached TwiML on a signed retry.
- The webhook duplicate window is seven days. Feedback bindings last 14 days. Contact preferences persist separately. A WhatsApp START cannot lift an email suppression. Email opt-out questions go to review. Review cannot bypass an active hold.
- The email worker can retry a definitely unavailable fetch or send twice, after 15 and 90 seconds. The existing draft and idempotency key are retained. Unknown send outcomes require review.
- For rollback, pause affected processing first. Retain both tables and the webhook inbox. Reconcile in-flight and uncertain attempts and preserve all holds before resuming any older consumer. Do not assume that a stored draft or provider acceptance proves delivery.

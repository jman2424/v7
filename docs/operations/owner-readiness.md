# Owner operations checks

## Before accepting customer traffic

- Check the deployed revision, public health and readiness. A healthy web process
  does not establish channel delivery. Check each channel in its own workspace.
- Use a controlled sender and receiver with permission. Check a website conversation,
  a signed inbound email, an owner-approved reply, a WhatsApp receipt and a phone
  transfer. Confirm each appears only in the expected workspace. Keep private message
  content and credentials out of evidence. Record time, channel, outcome and revision.
- For email, take over a thread and send another test message on that thread.
  It must wait for a decision. Resume channel rules and check a new routine enquiry.
  Existing reviews and any reply already authorised by an owner still stand.
- WhatsApp totals count the highest observed state per provider message for up
  to seven days from its first receipt. A read message counts once under read.
  Check the configured callback and provider console before resending. No receipts
  can also mean that status reporting has not been connected.

## AI credit

Home shows counts to users with cost access. The existing AI Budget worker records
a settlement check once per UTC day per processed workspace when enabled.
The comparison uses stored paid AI invoices, top-ups, recharges, wallet entries
and disputes. It cannot detect a payment missing from both local records.
It never grants credit or charges a card. The worker has other payment duties,
so do not enable it solely for this check.

Compare discrepancies against the provider invoice, refund and dispute history.
Allow for events in flight and verify the tenant and amount before replaying
an original signed event through the provider. Check the wallet before and
afterward. A monthly AI credit invoice is separate from the platform plan.
Do not create a new checkout to recover a missing entry.

## Restore checks

Business reliability runs an isolated synthetic restore drill on pull requests,
on the configured branches and Mondays at 04:17 UTC. Check its results and the
PostgreSQL isolation jobs. A production recovery exercise separately needs an
approved snapshot and an isolated destination. Follow [live backup](live-backup.md)
and keep outgoing delivery and payment workers disabled during a restore.

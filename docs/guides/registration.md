# Verified account creation

The console sign-in page offers **Create an account or request to join**.
Public signup is disabled until verification mail is configured. Existing sign-in is unaffected.
An already-issued verification code can still be entered until it expires if
mail sending is disabled afterward. This does not enable new signup requests.

## Server configuration

Set these as deployment secrets; never commit credentials:

- `SMTP_HOST`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM`: required.
- `SMTP_REPLY_TO`: optional monitored address for replies to account emails. Invalid addresses disable sending rather than inserting an unsafe header. This works with SMTP and Resend's HTTPS API.
- `SMTP_TLS_MODE`: `starttls` (default) or `ssl` for SMTP providers. Plaintext SMTP is unsupported.
- `SMTP_PORT`: default 587 for STARTTLS, 465 for TLS with SMTP providers.

For Resend, set `SMTP_HOST=smtp.resend.com` and `SMTP_USERNAME=resend`. Verification
mail then uses Resend's HTTPS Email API, which works on Render Free without outbound
SMTP ports. Set `SMTP_PASSWORD` to the Resend API key; this is also the password
Resend specifies for SMTP. `SMTP_TLS_MODE` and `SMTP_PORT` do not apply to this
Resend path. The Codex MCP OAuth connection does not authenticate Flask's email
requests. A public signup sender must use a domain verified for sending in Resend.
`SMTP_FROM=onboarding@resend.dev` disables public signup because that test sender
can only deliver to the Resend account owner. See Resend's
[Email API](https://resend.com/docs/api-reference/emails/send-email) and
[SMTP settings](https://resend.com/docs/send-with-smtp).

The server validates TLS certificates and authenticates before sending. Configure
the sender domain with your email provider. Live delivery has not been verified
until real provider configuration is supplied. There is no development-code fallback.
The public signup status checks the required settings and sender address; for SMTP
providers, it also checks the TLS mode and port. It cannot verify provider domain
status until sending. It returns only the configured From address so applicants
can identify the message in their inbox; it never returns credentials.

A signed-in platform administrator can send one fixed test message from
**Errors & health** with **Send test email**. The message goes only to that
admin’s own account address. The action is CSRF-protected, limited to 3 sends
per hour, and recorded in the audit log. It does not create a signup or
application.

Console signup reads and submissions have a 20-second deadline, including reading
the response body. Leaving the signup form cancels pending requests. A timed-out
submission is not retried automatically: use **Check request status** before
submitting again, since the server might have completed it.

For an existing Render service, add the four required `SMTP_*` settings in
the service's Environment settings and redeploy. The `render.yaml` entries prompt
for secrets when creating a new Blueprint, but Render does not add `sync: false`
values to an existing service during a Blueprint update. Use a verified sender
address or domain accepted by your mail provider. If sending fails, the signup
endpoint returns 503 and the server log records the exception type without the
email address, password, or code. For Resend, the request succeeds only after its
HTTPS API returns an email ID; this confirms acceptance, not inbox delivery. A
failed send can be retried without waiting for the email cooldown; an accepted
send still has the normal 60-second limit.

## Access model

The public signup journey is: apply, verify the email code, sign in and set up
an authenticator, wait for business approval, then choose a plan and pay. No
payment is taken with the application. Eligible standard businesses can be
approved automatically when auto-screening is enabled; flagged or mixed
activities wait for a personal review. Every management account still requires
an authenticator at sign-in.

1. An applicant submits email, password, company key and either owner or join.
   Signup, account management and sign-in accept email addresses up to 254 characters.
   Account creation validates ASCII mailbox syntax before storing credentials.
2. A code is emailed, valid for ten minutes and five attempts. The browser receives
   only an opaque request ID. Passwords use scrypt; codes use keyed hashes.
3. Verified owners receive a clean, payment-gated workspace. They must sign in with
   password and authenticator, then wait for business approval before paying
   through Subscription. Business data edits, team management and agent use
   unlock only after verified Stripe payment records.
4. Verified join requests appear in the tenant owner's **Team access** section.
   Approval creates `business_staff` with no cost or subscription permissions.
   Rejection creates no account. The applicant is emailed the decision when mail is
   configured. Applicants can also refresh signup status. Pending requests expire in 30 days.
5. Approved staff must also complete password and authenticator verification.

New and reset managed-account passwords use scrypt, including all accepted password
characters. Existing bcrypt passwords remain usable; reset them to replace their
legacy hashes. Signup passwords already use scrypt.

Owners cannot approve requests for other businesses. Client-supplied roles,
permissions or payment flags cannot grant access. CSRF, same-origin checks and
shared login throttling protect signup mutations; email requests also have a
60-second cooldown and a five-per-day limit per address. Codes cannot be replayed.

`service/registration.py` holds the workflow, `registration_mail.py` sends mail,
`routes/auth_routes.py` exposes signup, and the admin API handles owner decisions.
Registration records use the private `SECURITY_DB_PATH` database with SQLite, or
the private PostgreSQL schema when that backend is configured. Credentials are
cleared on expiry, rejection or completion. PostgreSQL staff approval writes the
account document and request decision in the same tenant-locked transaction.
PostgreSQL owner signup also commits the workspace, owner account and approved
request together; a failed transaction leaves no partial workspace.
Keep SQLite databases and business files on durable, access-restricted storage
together. With SQLite, operator recovery is required if workspace creation is interrupted
between publication and the request status update.

Checks: `python -m pytest tests/test_registration.py tests/test_business_access.py -q`
and, from `frontend`, `npm run check` and `npm run build`.

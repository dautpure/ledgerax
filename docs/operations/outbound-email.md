# Sending e-mail (invoices, quotes, reminders)

Users e-mail documents to their customers from the app. Amazon SES sends them
from `mail@<sending domain>`, with the user's company name in front. Replies go
to the company's own mailbox (`Reply-To`).

| Environment | Sending domain | State |
|---|---|---|
| Staging | `in-staging.ledgerax.com` | set in `infra/cdk.json`; **every e-mail goes to `info@forcelocker.com`** |
| Production | `mail.ledgerax.com` (planned) | `sending_domain` is `null`: the app hides *Send by e-mail* |

Staging uses the domain that already receives receipts, so it needs no new DNS
records.

## How it works

```mermaid
flowchart LR
  A[User clicks Send] --> B[App saves the e-mail]
  B --> C[Amazon SES<br>Frankfurt]
  C --> D[Customer]
  C -->|delivered, bounced, spam| E[Queue]
  E --> F[Report forwarder<br>Lambda]
  F -->|signed HTTPS| G["Ledgerax /outbound/events/"]
```

* The web task sends with its own AWS role. There is no password or key.
* A report that comes while staging sleeps is handed over after you wake it.
* Other e-mail from Ledgerax itself (sign-up, team, deadlines) doesn't use this
  yet; it is still only written to the log. Set `LEDGERAX_EMAIL_BACKEND` to
  `ledgerax.core.ses.SesEmailBackend` and `DEFAULT_FROM_EMAIL` to an address on
  the sending domain to send that too.

## Set it up (staging)

The deploy creates everything on AWS. New SES accounts are in a *sandbox*: they
only send to addresses you verified. For staging that is enough.

1. **Check the domain.** AWS console, region *Europe (Frankfurt)* → *Amazon SES*
   → *Identities* → `in-staging.ledgerax.com`. Check: the status is
   **Verified**. If not, add the CNAME records from
   [Receiving e-mail](inbound-email.md) first.
2. **Verify the test address.** *Identities → Create identity → Email address*,
   type `info@forcelocker.com`, click **Create identity**, and click the link in
   the e-mail that AWS sends there. Check: its status is **Verified**.
3. **Try it.** Wake staging, open a final invoice, click **Send by e-mail** and
   **Send**. Check: it is in the `info@forcelocker.com` mailbox with the PDF, the
   subject starts with `[to …]`, and the invoice says *Delivered* within a few
   minutes.
4. **Try a failure.** Not possible through the app on staging, because every
   e-mail goes to the test address. *Amazon SES → Identities →
   in-staging.ledgerax.com → Send test email* with scenario **Bounce** and
   configuration set `ledgerax-staging` shows that reports reach the app: the
   log group `…ReportForwarderLogs…` has a line with `Bounce` and `taken`.

## Production (go-live)

1. Do the production steps of [Receiving e-mail](inbound-email.md) first; the
   reports use the same signing secret.
2. Set `sending_domain` to `mail.ledgerax.com` for `prod` in `infra/cdk.json` and
   deploy. Leave `mail_redirect_to` out.
3. Add the three CNAME records from the outputs `SendingDkimName…` and
   `SendingDkimTarget…` of `Ledgerax-prod-Mail` at Cloudflare (*DNS only*).
   Check: the identity is **Verified**.
4. **Leave the sandbox.** *Amazon SES → Account dashboard → Request production
   access*. Choose *Transactional*. AWS answers within 96 hours
   ([AWS](https://docs.aws.amazon.com/ses/latest/dg/request-production-access.html),
   checked 30 December 2026). Until then customers get nothing.
5. Add a DMARC record for `ledgerax.com` if there is none, so mailbox providers
   trust the domain.
6. Add an alarm on the bounce and complaint rate: AWS can pause an account that
   sends to too many wrong addresses.

## When something goes wrong

1. *The mail service refused the e-mail*: the web log has a line `Customer mail
   … refused` with the reason. `MessageRejected` with *not verified* means step 1
   or 2 above is not done; `AccessDenied` means the role misses a right.
2. An e-mail stays on *Sent*: look at the log group of the report forwarder.
   `later` with 302 means staging is asleep. After about 7 days a report goes to
   the queue in output `FailedReportsQueue`.
3. An address that bounced or complained is on the *Suppression list* in SES and
   is refused from then on. Remove it there when the address is right after all.

## Costs

About $0.10 per 1,000 e-mails, plus the size of the attachments
([SES pricing](https://aws.amazon.com/ses/pricing/)). The other parts stay
within cents.

## Switch it off

Set `sending_domain` to `null` and deploy. The app then hides **Send by
e-mail**; the history stays.

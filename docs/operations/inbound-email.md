# Receiving e-mail (receipts by e-mail)

Customers mail receipts to `receipts+<label>@<inbound domain>`. Each company
has its own label. There is **one hidden address per environment** and no
mailbox: nobody logs in, and customers never get an account for it.

| Environment | Inbound domain | State |
|---|---|---|
| Staging | `in-staging.ledgerax.com` | set in `infra/cdk.json`; works after the DNS records below |
| Production | `in.ledgerax.com` (planned) | `inbound_domain` is `null` until go-live |

## How a mail travels

```mermaid
flowchart LR
  A[Customer] -->|MX record| B[Amazon SES<br>Frankfurt]
  B -->|raw mail| C[(S3, 30 days)]
  B -->|notice| D[Queue]
  D --> E[Mail receiver<br>Lambda]
  E -->|signed HTTPS| F["Ledgerax /inbound/email/"]
  F --> G[Receipt inbox]
```

* Cloudflare holds only the DNS records. The mail itself goes straight to AWS.
* SES checks for spam and viruses. A mail that fails is not passed on.
* The app must answer that it took the mail. Until then the queue offers it
  again every 15 minutes, for about 7 days. **A mail that arrives while staging
  sleeps comes in after you wake it.**
* After that it goes to a second queue (*Failed*) for another 7 days.
* Raw mails are deleted after 30 days. The receipts are in the documents vault
  by then, with their own 7-year retention.

## Set it up (staging)

The deploy creates everything on AWS. Do these steps once, after it finished.

1. **Read the records.** AWS console, region *Europe (Frankfurt)* →
   *CloudFormation* → stack **Ledgerax-staging-Mail** → tab *Outputs*. Or:

    ```bash
    aws cloudformation describe-stacks --region eu-central-1 \
      --stack-name Ledgerax-staging-Mail \
      --query "Stacks[0].Outputs[].[OutputKey,OutputValue]" --output table
    ```

2. **Add four records in Cloudflare**: *ledgerax.com → DNS → Records → Add record*.

    | Type | Name | Content | Setting |
    |---|---|---|---|
    | MX | `in-staging` | `inbound-smtp.eu-central-1.amazonaws.com` | Priority `10` |
    | CNAME | output `DkimName1` | output `DkimTarget1` | Proxy off (*DNS only*) |
    | CNAME | output `DkimName2` | output `DkimTarget2` | Proxy off (*DNS only*) |
    | CNAME | output `DkimName3` | output `DkimTarget3` | Proxy off (*DNS only*) |

    The CNAME records prove to AWS that the domain is yours. Your existing mail
    records for `ledgerax.com` stay as they are.

3. **Wait for AWS.** Console → *Amazon SES* → *Identities* →
   `in-staging.ledgerax.com`. Check: the status is **Verified**. This usually
   takes minutes, at most 72 hours.
4. **Check the rule.** *Amazon SES → Email receiving*. Check: rule set
   `ledgerax-inbound` is **Active**.
5. **Try it.** On staging open *Purchases → Receipt inbox*, copy the company's
   address and mail a PDF to it. Check: within a minute it is in the inbox.

## When a mail doesn't arrive

1. DNS: `dig +short MX in-staging.ledgerax.com` must show the AWS address.
2. S3 bucket of the stack, folder `mail/`: is the raw mail there? If not, SES
   never got it, or the domain is not verified.
3. Log group of the receiver (*CloudWatch → Log groups*,
   `Ledgerax-staging-Mail-ReceiverLogs…`). Each mail has one line with a result:
   `taken`, `refused` (spam or virus), `ignored` or `later` with the reason.
   `later` with 302 means staging is asleep; 403 means the secret differs, so
   deploy again.
4. `taken` but not in the inbox? The label is unknown or was replaced, or the
   mail held no receipt. See *Receipts by e-mail* in the Help center.
5. *Failed* queue: SQS → the queue in output `FailedMailQueue` → **Start DLQ
   redrive** offers the mails again.

## Costs

Amazon SES bills per mail received: $0.10 per 1,000 mails plus $0.09 per 1,000
blocks of 256 KB. New SES accounts start on the *Essentials* plan, which has no
monthly fee and $0.16 per 1,000 mails; you can switch to pay-per-use
([SES pricing](https://aws.amazon.com/ses/pricing/), checked 27 December 2026).
A thousand mails of 2 MB cost about $1. The secret adds $0.40 a month. The
other parts stay within cents.

## Production

1. Set `domain` and `certificate_arn` for `prod` first; mail is only handed over
   HTTPS.
2. Set `inbound_domain` to `in.ledgerax.com` in `infra/cdk.json` and deploy.
3. Do the steps above with stack `Ledgerax-prod-Mail` and name `in`.
4. Add an alarm on the *Failed* queue, so a lost receipt is noticed.

Staging and production share one AWS account, and SES allows one active rule set
per account. That is why the rule set is its own stack, `Ledgerax-MailRules`,
and each environment adds its own rule.

## Switch it off

Set `inbound_domain` to `null` and deploy. The app then hides the address. Next
delete the stack `Ledgerax-<environment>-Mail` by hand and remove the DNS
records. The bucket with raw mails is kept; empty and delete it yourself.

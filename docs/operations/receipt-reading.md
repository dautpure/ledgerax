# Reading receipts with AI

Photos and PDFs in the receipt inbox are read by Claude on Amazon Bedrock, in
Ledgerax's own AWS account. E-invoices (UBL) are read without AI.

| | |
|---|---|
| Model | Picked per customer account by the platform admin; standard is Claude Haiku 4.5, inference profile `eu.anthropic.claude-haiku-4-5-20251001-v1:0` |
| Called from | Frankfurt (`eu-central-1`), endpoint `bedrock-runtime` |
| Read in | One of Frankfurt, Stockholm, Milan, Spain, Ireland or Paris; AWS picks. Never outside the EU |
| Settings | `LEDGERAX_RECEIPT_AI` (main switch), `LEDGERAX_RECEIPT_AI_REGION` |
| Per account | *AI receipt reading* on the customer account in `/platform/`; off by default |

AI reading is off for every account until the platform admin switches it on: see
[Platform admin](../help/platform-admin.md). Changing the model there needs no
deployment.

Why this profile: in Frankfurt AWS offers this model only through an `eu.` or a
`global.` profile on the `bedrock-runtime` endpoint
([model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-anthropic-claude-haiku-4-5.html),
checked 27 December 2026). A `global.` profile may send receipts outside the EU,
so don't use it.

## Costs and choosing another model

Prices per million tokens in the EU
([price list](https://platform.claude.com/docs/en/about-claude/pricing) plus 10%
for an `eu.` profile):

| Model | Bedrock model | In | Out |
|---|---|---|---|
| Claude Haiku 5.5 | `anthropic.claude-haiku-5-5` | $0.11 | $0.55 |
| **Claude Haiku 4.5** (standard) | `anthropic.claude-haiku-4-5-20251001-v1:0` | $1.10 | $5.50 |
| Claude Sonnet 5.5 | `anthropic.claude-sonnet-5-5` | $2.20 | $11 |

A receipt of a page or two costs roughly half a cent with Haiku 4.5 (an estimate).

**Haiku 5.5 is the one we want**, but on 27 December 2026 AWS refused it for our
account (*403, not available for this account*). Try it again in the Bedrock
playground now and then, or ask AWS Sales. Once it answers there, pick
it for an account in the admin console.

A cheaper model can misread more. Nothing is booked without a person, and the
review screen compares the VAT lines with the total and each VAT amount with its
rate, so amounts that don't fit together are flagged. A wrong date or supplier
is not caught that way.

The app may use the three models above. To offer another one, add it to
`ledgerax/receipts/ai_models.py` and to `RECEIPT_AI_MODELS` in
`infra/ledgerax_infra/config.py` (the permission), switch it on as below, and
deploy. Take only a model that has an `eu.` profile; Claude Opus 5.6 and
Sonnet 5.6 have none.

## Switch the model on (once per AWS account)

AWS makes a Marketplace subscription when someone uses the model for the first
time. The app may not do that, so do it by hand, as an administrator.

1. AWS console, region *Europe (Frankfurt)* → *Amazon Bedrock* → *Model
   catalog* → the model → open it in the playground.
2. If the playground asks for an inference profile, choose the **EU** one.
3. Send *Hello*. Check: Claude answers. If you get *access denied*, wait up to
   15 minutes and try again. The account needs a valid payment method.

For models before Claude Opus 4.7, so also Haiku 4.5, AWS may first ask for a
use case form, once per account
([model access](https://docs.aws.amazon.com/bedrock/latest/userguide/model-access.html)).

## Read a receipt again

Open the receipt in *Purchases → Receipt inbox* and click **Read again**.
Check: *Read by* says *AI* and *AI scans this month* went up by one.

## When a receipt is not read

The app's log has a line `Receipt AI answered` for every answer: the model,
tokens, file size and the names of the fields that were filled, never what is on
the receipt. If `input_tokens` is only slightly above what the instructions take
(about a thousand, an estimate), the file did not reach the model.

Open it: the yellow note says why.

| Note | Meaning |
|---|---|
| *AI reading is not available right now* | AWS refused the request. Look in the app's log for `Receipt AI is not set up right`; the number behind it is the cause: 403 is access (do the steps above), 404 or 400 the model or the request. |
| *The AI doubts that this is a receipt or invoice* | The AI answered, the details it read are filled in and the scan counts. The note says what the AI thinks the file is. |
| *This does not look like a receipt or invoice, and no details could be read* | The AI answered but found nothing to read. The note says what the AI saw. The scan counts. |
| *This is a credit note*, *a payment reminder*, *a quote, order or pro forma* | Reading works. The AI recognised a document that is not booked like a normal invoice. |
| *No details could be read; type them in* | The AI knew the kind of document, but could read nothing on it. The scan counts. |
| *The reading service did not answer* | A short failure or too many requests. **Read again** later. |
| *AI reading is off for your account* | The platform admin has not switched it on for this account, or `LEDGERAX_RECEIPT_AI` is not `bedrock`. |

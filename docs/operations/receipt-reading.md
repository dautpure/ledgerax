# Reading receipts with AI

Photos and PDFs in the receipt inbox are read by Claude on Amazon Bedrock, in
Ledgerax's own AWS account. E-invoices (UBL) are read without AI.

| | |
|---|---|
| Model | Claude Haiku 5.5, inference profile `eu.anthropic.claude-haiku-5-5` |
| Called from | Frankfurt (`eu-central-1`), endpoint `bedrock-runtime` |
| Read in | One of Frankfurt, Stockholm, Milan, Spain, Ireland or Paris; AWS picks. Never outside the EU |
| Settings | `LEDGERAX_RECEIPT_AI`, `LEDGERAX_RECEIPT_AI_MODEL`, `LEDGERAX_RECEIPT_AI_REGION` |

Why this profile: AWS doesn't offer the model in Frankfurt on the newer
`bedrock-mantle` endpoint, and on `bedrock-runtime` only through an `eu.` or a
`global.` profile
([model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-anthropic-claude-haiku-5-5.html),
checked 27 December 2026). A `global.` profile may send receipts outside the EU,
so don't use it.

## Costs and choosing another model

Claude Haiku 5.5 is the cheapest Claude model: about $0.11 per million tokens
in and $0.55 out in the EU
([prices](https://platform.claude.com/docs/en/about-claude/pricing), plus 10% for
an `eu.` profile). A receipt of a page or two costs roughly a tenth of a cent
(an estimate). Claude Opus 5.5 costs 40 times as much per token.

A cheaper model can misread more. Nothing is booked without a person, and the
review screen compares the VAT lines with the total and each VAT amount with its
rate, so amounts that don't fit together are flagged. A wrong date or supplier
is not caught that way.

If too much is misread, set `receipt_ai_model` for the environment in
`infra/cdk.json`, for example `anthropic.claude-sonnet-5-5` or
`anthropic.claude-opus-5-5`, switch that model on as below, and deploy. The
permission follows the setting. Take only a model that has an `eu.` profile;
Claude Opus 5.6 and Sonnet 5.6 have none.

## Switch the model on (once per AWS account)

AWS makes a Marketplace subscription when someone uses the model for the first
time. The app may not do that, so do it by hand, as an administrator.

1. AWS console, region *Europe (Frankfurt)* → *Amazon Bedrock* → *Model
   catalog* → **Claude Haiku 5.5** → open it in the playground.
2. If the playground asks for an inference profile, choose the **EU** one.
3. Send *Hello*. Check: Claude answers. If you get *access denied*, wait up to
   15 minutes and try again. The account needs a valid payment method.

There is no use case form for this model; AWS asks that only for models before
Claude Opus 4.7
([model access](https://docs.aws.amazon.com/bedrock/latest/userguide/model-access.html)).

## Read a receipt again

Open the receipt in *Purchases → Receipt inbox* and click **Read again**.
Check: *Read by* says *AI* and *AI scans this month* went up by one.

## When a receipt is not read

Open it: the yellow note says why.

| Note | Meaning |
|---|---|
| *AI reading is not available right now* | AWS refused the request. Look in the app's log for `Receipt AI is not set up right`; the number behind it is the cause: 403 is access (do the steps above), 404 or 400 the model or the request. |
| *The reading service did not answer* | A short failure or too many requests. **Read again** later. |
| *AI reading is off* | `LEDGERAX_RECEIPT_AI` is not `bedrock`. |

# Staging domain (staging.ledgerax.com)

!!! danger "Staging only."
    This is how staging, which has no load balancer and sleeps, gets a fixed
    HTTPS address. Production keeps its load balancer and uses
    `domain` + `certificate_arn` on that load balancer instead.

## What you get

* **https://staging.ledgerax.com** is the one address for staging. While
  staging sleeps it shows the **Wake staging** page; once awake the same
  address shows the app. Bookmarks such as `/invoices/` keep working.
* HTTPS with a free AWS certificate. Session and CSRF cookies are now
  `Secure`, and HSTS is on for this host name.
* The web task only accepts traffic from CloudFront. Its own
  `http://ec2-….compute.amazonaws.com:8000` address no longer answers.
* The old staging link (the Lambda function URL) still works and now
  redirects to https://staging.ledgerax.com.
* Extra cost: expected under $1 a month. AWS bills every KeyValueStore API call
  ($1 per 1,000), so the power function only makes one when the route changes,
  to confirm a change, and once a day. (Until the end of December 2026 it made
  one on every check, about $9 a month.) Normal staging traffic fits in
  CloudFront's free allowance.
  Staging still has no load balancer and still sleeps.

## How it works

```mermaid
flowchart LR
  B[Browser] -->|https://staging.ledgerax.com| CF[CloudFront<br/>certificate from us-east-1]
  CF --> FN{CloudFront Function<br/>app_host in KeyValueStore?}
  FN -->|yes| T[Web task :8000<br/>only CloudFront may connect]
  FN -->|no: asleep or waking| R[302 to /_staging/status]
  R --> L[Staging link<br/>Wake page]
  P[Power function<br/>wake, sleep, every 5 min,<br/>on every task change] -->|writes / deletes app_host| KVS[(KeyValueStore)]
```

* The power function (`infra/ledgerax_infra/staging_power/handler.py`) already
  knows which task is running and healthy. It now also writes that task's host
  name into a CloudFront KeyValueStore (`app_host`), and deletes it when
  staging sleeps. It runs on wake and sleep, every 5 minutes, and on every ECS
  task change, so a new task is reachable within seconds of becoming healthy.
  It remembers the last route in the SSM parameter `/ledgerax/staging/power-route`
  (free) and leaves the KeyValueStore alone while nothing changed.
* A CloudFront Function (`staging_power/edge_router.js`) reads `app_host` on
  every request and sets the app origin's domain name to that task. The app
  origin itself fixes the rest (HTTP, port 8000, short timeouts, the
  `X-Ledgerax-Proto` header) and forwards the visitor's `Host`
  (`staging.ledgerax.com`). Only the domain name is changed in the function:
  CloudFront rejects changing port or protocol there (`FunctionValidationError`,
  found on the first deploy). Without a task, the function redirects to
  `/_staging/status?go=1`: the asleep or waking page, which opens `/` by
  itself once the app is ready (`/healthz` answers 503 instead).
* `/_staging/status`, `/_staging/wake` and `/_staging/sleep` are a separate
  CloudFront behavior that always reaches the staging link. The **Sleep
  staging** button in the app posts to `/_staging/sleep`.
* If the task disappears between two checks, CloudFront shows the status page
  instead of an error.
* Nothing is cached: every request goes to the app, as before.
* CloudFront tells the app the visitor used HTTPS with the header
  `X-Ledgerax-Proto` (CloudFront may not set `X-Forwarded-Proto`); staging sets
  `DJANGO_SECURE_PROXY_SSL_HEADER=HTTP_X_LEDGERAX_PROTO`. As an origin custom
  header it overwrites any such header a visitor sends, and the task only accepts CloudFront's
  addresses (AWS prefix list `com.amazonaws.global.cloudfront.origin-facing`).

Between CloudFront and the task the traffic is plain HTTP inside AWS's network,
as staging was before. Production must not copy this: it keeps HTTPS on its
load balancer.

## One-time setup (you, about 15 minutes)

The domain `ledgerax.com` is registered at Cloudflare and its DNS stays there.
In Cloudflare, keep both records below on **DNS only** (grey cloud): CloudFront
already does HTTPS and a second proxy in front breaks the certificate check.

1. **Certificate.** In the AWS console switch the region to **US East (N.
   Virginia) us-east-1** (CloudFront only uses certificates from there). Open
   **Certificate Manager → Request → Request a public certificate**, enter
   `staging.ledgerax.com`, choose **DNS validation**, and request it.
2. Open the certificate. Under **Domains** copy the **CNAME name** and **CNAME
   value**. In Cloudflare, **ledgerax.com → DNS → Records → Add record**:
   type `CNAME`, name = the CNAME name without `.ledgerax.com` at the end
   (it starts with `_`), target = the CNAME value, proxy **off**. Save.
3. Wait until the certificate shows **Issued** (usually 2 to 10 minutes) and
   copy its **ARN** (`arn:aws:acm:us-east-1:806035884891:certificate/…`).
4. The ARN goes in `infra/cdk.json` under `environments.staging.certificate_arn`
   (done for `…/certificate/0c3361fc-…`). Merge to `main` only once the
   certificate is **Issued**: CloudFront refuses a pending one and the deploy
   would roll back. The deploy creates CloudFront (5 to 15 minutes the first time).
5. In CloudShell, read the CloudFront address:

    ```bash
    aws cloudformation describe-stacks --stack-name Ledgerax-staging-App \
      --query "Stacks[0].Outputs[?OutputKey=='CloudFrontDomain'].OutputValue" --output text
    ```

6. In Cloudflare add: type `CNAME`, name `staging`, target the
   `dxxxxxxxxxxxxx.cloudfront.net` address from step 5, proxy **off**. Save.
7. Open https://staging.ledgerax.com. You see the app, or the Wake page when
   staging is asleep.

Leave the validation record from step 2 in place: AWS renews the certificate
with it every year.

## Checks and commands (CloudShell)

```bash
STACK=Ledgerax-staging-App
q() { aws cloudformation describe-stacks --stack-name $STACK \
  --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text; }
q AppUrl            # https://staging.ledgerax.com
q CloudFrontDomain  # the CNAME target
q StagingLink       # the old function URL (redirects to the domain)
curl -s https://staging.ledgerax.com/healthz      # {"status": "ok", "version": ...} when awake
curl -s https://staging.ledgerax.com/_staging/status | head -5
# What CloudFront routes to right now:
KVS=$(aws cloudfront list-key-value-stores --query "KeyValueStoreList.Items[?contains(Name,'EdgeRoute')].ARN" --output text)
aws cloudfront-keyvaluestore get-key --kvs-arn "$KVS" --key app_host
```

## When something is wrong

| You see | Why | Fix |
| --- | --- | --- |
| Browser: "can't find staging.ledgerax.com" | Step 6 not done, or a typo in the CNAME | Check the `staging` record in Cloudflare |
| Certificate error / "too many redirects" | The Cloudflare record is proxied (orange cloud) | Set both records to **DNS only** |
| Wake page stays on "awake, opening the app" | The route was not written yet | Wait up to 5 minutes and reload. Check the `PowerFunction` logs for `route_error`. If someone changed the KeyValueStore by hand, run `aws ssm delete-parameter --name /ledgerax/staging/power-route`: the next check then compares and repairs the route |
| Django "Bad Request (400)" | A host name other than staging.ledgerax.com reached the app | Use https://staging.ledgerax.com |

## Undoing it

Set `certificate_arn` back to `null` in `infra/cdk.json` and deploy. CloudFront
and the KeyValueStore are removed, the task accepts port 8000 from the internet
again and the function URL is the staging link, as before. Then delete the
`staging` CNAME in Cloudflare.

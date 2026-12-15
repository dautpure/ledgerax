# Staging sleep and wake

!!! danger "Staging only. Never do this in production."
    Production is always on, keeps its load balancer, its NAT gateways and its
    private subnets. `infra/ledgerax_infra/config.py` refuses
    `sleep_when_idle` and `load_balancer: false` for `prod`, so a copy-paste
    into the prod block fails at `cdk synth`.

## Why

Staging is used for a few hours at a time. Running it around the clock costs
about $70 a month; most of that is the load balancer, the web task and the
database running while nobody looks. Now staging only costs money while it is
awake.

## How it works

| | Asleep | Awake |
| --- | --- | --- |
| Web tasks (ECS) | 0 | 1, with its own public address |
| Database (RDS) | stopped | running |
| Staging link | shows **Wake staging** | redirects to the app |

* **The staging link** is the `AppUrl` output of the `Ledgerax-staging-App`
  stack (a Lambda function URL like
  `https://abc123.lambda-url.eu-central-1.on.aws/`). Bookmark it. Its address
  never changes. Any path works: `<link>/invoices/` opens invoices once awake.
* **Waking** takes about 5 to 10 minutes: the database starts first, then the
  web task. The page refreshes itself and opens the app when it is ready.
* **The app's own address changes** every time a task starts
  (`http://ec2-…​.eu-central-1.compute.amazonaws.com:8000`), so always go
  through the link. You sign in again after each wake.
* **Going to sleep** happens when
    * you press **Sleep staging** (top bar of the app, and the header of the
      platform admin console) or **Sleep now** on `<link>/status`, or
    * it is **01:00 UTC** (02:00 Amsterdam in winter, 03:00 in summer;
      `nightly_sleep_hour_utc`), as a safety net in case you forget.
* **No automatic idle sleep** (owner's choice, `idle_minutes: 0`). Setting
  `idle_minutes` to, say, `120` would also sleep staging after 2 hours without
  signed-in activity.
* **Your data is kept.** Sleeping stops the database server; it does not delete
  anything. Only unsaved typing in an open form is lost, so save first.
* **Deploys wake staging.** Merging to `main` starts the database before the
  new version rolls out. Staging then stays awake until you press Sleep or
  the nightly sleep.
* **RDS restarts a stopped database after 7 days.** The 5-minute check sees
  that staging should be asleep and stops it again.

When `idle_minutes` is above 0, "activity" means a request from a signed-in person. The app logs
`LEDGERAX_ACTIVITY` (at most once a minute per process,
`ledgerax.core.middleware.ActivitySignalMiddleware`) and a CloudWatch Logs
metric filter counts it. Health checks, bots and the sign-in page do not
count, so internet scanners cannot keep staging awake.

## The pieces (all in `Ledgerax-staging-App`)

* `PowerFunction` (`infra/ledgerax_infra/staging_power/handler.py`): the
  staging link, the 5-minute check and the nightly sleep. The wanted state is
  in the SSM parameter `/ledgerax/staging/power`.
* `WakeBeforeDeploy`: a custom resource that starts the database on every
  deploy and waits until it is available.
* `ActivityMetric` (only with `idle_minutes` > 0): the metric filter
  (`Ledgerax/staging` → `UserActivity`).
* The **Sleep staging** button: `templates/_staging_power.html`, shown only
  when `LEDGERAX_STAGING_POWER_URL` is set (staging). `config/settings/prod.py`
  forces it empty, so production never shows it.
* `WebService`: the ECS service, without a load balancer. Its security group
  accepts port 8000 from the internet; the database still only accepts the
  web tasks and stays in the isolated subnets.

## Things to know

* The staging link has no password. Anyone who has it can wake or sleep
  staging. The worst case is about $0.05 an hour until you or the nightly sleep put it back to sleep, so
  keep the link to yourself rather than publishing it.
* With the staging domain (`https://staging.ledgerax.com`, see
  [Staging domain](staging-domain.md)) that address replaces the function URL
  as the staging link: it shows the Wake page while asleep and the app once
  awake, over HTTPS. Without a domain the app is served over plain HTTP on
  port 8000 on the task's own address.
* The daily reminder job (06:00 UTC) fails while staging is asleep. That is
  harmless; it runs on the days staging is awake at 06:00.
* If you forget to press Sleep, the nightly sleep catches it. A full day
  awake costs about $1.20.

## Commands (CloudShell)

```bash
URL=$(aws cloudformation describe-stacks --stack-name Ledgerax-staging-App \
  --query "Stacks[0].Outputs[?OutputKey=='AppUrl'].OutputValue" --output text)
echo "$URL"                       # the staging link
FN=$(aws cloudformation describe-stack-resources --stack-name Ledgerax-staging-App \
  --query "StackResources[?starts_with(LogicalResourceId,'PowerFunction') && ResourceType=='AWS::Lambda::Function'].PhysicalResourceId" --output text)
aws lambda invoke --function-name "$FN" --payload '{"action":"wake","by":"cli"}' \
  --cli-binary-format raw-in-base64-out /dev/stdout
aws lambda invoke --function-name "$FN" --payload '{"action":"sleep","by":"cli"}' \
  --cli-binary-format raw-in-base64-out /dev/stdout
```

## Cost (eu-central-1, December 2026 prices)

| | Always on (before) | Asleep | Per awake hour |
| --- | --- | --- | --- |
| Load balancer + its 2 public IPv4 | ~$27/month | none | none |
| Web task (0.5 vCPU, 1 GB) + its public IPv4 | ~$24/month | $0 | ~$0.033 |
| Database db.t4g.micro | ~$14/month | $0 | ~$0.019 |
| Database storage 20 GB, secrets, logs, Lambda | ~$4.5/month | ~$4.5/month | none |
| **Total** | **~$70/month** | **~$4.5/month** | **~$0.05** |

So 60 awake hours in a month comes to about $8.

## Undoing it

In `infra/cdk.json` under `environments.staging`, set `sleep_when_idle` to
`false` and `load_balancer` to `true` (or remove both), then deploy. The load
balancer comes back with a new address; the staging link and the schedules
are removed.

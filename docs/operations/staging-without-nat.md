# Staging without a NAT gateway

!!! danger "Staging only. Never do this in production."
    Production keeps its NAT gateways and runs its Fargate tasks in private
    subnets with no public IP. The CDK config refuses
    `tasks_in_public_subnets` for `prod` (`infra/ledgerax_infra/config.py`),
    so a copy-paste into the prod block fails at `cdk synth`.

Staging also has no load balancer and sleeps when idle: see
[Staging sleeps when idle](staging-sleep.md).

## Why

A NAT gateway costs about $0.045 an hour plus data, so roughly $33 to $38 a
month, whether staging is used or not. Staging holds only demo data, so we
trade a little network isolation for that money.

## What changes on staging

Set in `infra/cdk.json` under `environments.staging`:

```json
"nat_gateways": 0,
"tasks_in_public_subnets": true
```

| | Staging (this setting) | Production |
| --- | --- | --- |
| NAT gateway | none | one per AZ |
| Web and daily-job tasks | public subnets, public IPv4 | private subnets, no public IP |
| Inbound to tasks | only the load balancer's security group, port 8000 | same |
| Database | isolated `data` subnets, not publicly accessible | same |
| Outbound (ECR, Secrets Manager, CloudWatch Logs, SES) | internet gateway | NAT gateway |

* The `app` subnets stay in place (same name and CIDR), just without a route
  out, so nothing that uses them is replaced.
* The database is pinned to the `data` subnet group by name, so its subnet
  group and the RDS instance are **not** replaced. `cdk synth` shows the
  staging Data stack unchanged, and all prod templates unchanged.
* Each running task's public IPv4 costs about $3.65 a month, so the net
  saving with one web task is about $30 to $35 a month.
* ECR image layers still come through the S3 gateway endpoint (free).

## Deploying it

The normal staging deploy (merge to `main`) applies it. The Network stack goes
first and removes the NAT gateway; the App stack then moves the tasks to the
public subnets with a rolling deployment. For the minute or two in between,
the old tasks have no outbound internet. They keep serving pages (the database
is inside the VPC), but a task that restarts in that window cannot pull its
image until the App stack finishes. That is acceptable on staging.

The Network stack keeps exporting the old `app` subnet ids for this one
deploy, because the App stack that is live before it still imports them.
Once staging has deployed, that `export_value` loop in
`infra/ledgerax_infra/network_stack.py` may be removed.

## Undoing it

Set `nat_gateways` back to `1` and remove `tasks_in_public_subnets` (or set it
to `false`), then deploy. The NAT gateway and the routes come back and the
tasks move back to the private subnets.

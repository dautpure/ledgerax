# AWS setup (one-time)

These steps need an AWS administrator and are done once by hand. After that
every deploy runs from GitHub Actions without stored AWS keys.

## 1. Accounts

The roadmap recommends separate AWS accounts for staging and production under
AWS Organizations. One account for both also works to start: put the same id
in both places below.

Edit `infra/cdk.json` and replace the placeholders:

* `ecr_account`: the account holding the shared image repository (use the staging account).
* `environments.staging.account` and `environments.prod.account`.
* Optional: `domain` and `certificate_arn` (an ACM certificate in eu-central-1).
  **Cognito sign-in with MFA needs a domain and certificate**; without them the
  environment uses local password sign-in over the load balancer's HTTP URL.

## 2. Bootstrap CDK and create the GitHub deploy role (per account)

```bash
cd infra
python -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
npx aws-cdk@2 bootstrap aws://<ACCOUNT_ID>/eu-central-1
npx aws-cdk@2 deploy Ledgerax-GithubOidc-staging      # and Ledgerax-GithubOidc-prod if a separate account
npx aws-cdk@2 deploy Ledgerax-Ecr                     # once, in the ECR account
```

!!! tip "Running this in AWS CloudShell"
    CloudShell's home folder has only 1 GB and is group-writable, which breaks
    a default install. Use:

    ```bash
    python3 -m venv /tmp/cdkvenv && . /tmp/cdkvenv/bin/activate
    pip install --no-cache-dir -q -r requirements.txt
    export JSII_RUNTIME_PACKAGE_CACHE=disabled
    export npm_config_cache=/tmp/npm
    npx aws-cdk@2 deploy Ledgerax-GithubOidc-staging Ledgerax-Ecr
    ```

If the account already has a GitHub OIDC provider, set `create_provider=False`
for that stack in `infra/app.py`.

Note the `DeployRoleArn` output of each OIDC stack.

## 3. GitHub settings

* **Environments** (Settings → Environments): create `staging` and
  `production`. Give `production` required reviewers (you) so every
  production deploy waits for approval.
* **Environment variables**, in each environment:
  * `AWS_DEPLOY_ROLE_ARN`: the role ARN from step 2;
  * `APP_URL`: the environment's URL (after the first deploy; the `AppUrl` stack output). Only shown as a link on the deploy job; the health check reads the stack output itself. On staging it is the staging link (see `staging-sleep.md`).
* **Repository variable**: `ECR_ACCOUNT_ID`.
* **Branch protection** on `main`: require a pull request and the CI checks.

## 4. First deploy

Merge to `main`. The Deploy workflow builds the image, pushes it as
`ledgerax:<git sha>` and runs `cdk deploy "Ledgerax-staging-*"`. The first
deploy creates the VPC, RDS and the service, which takes about 20 minutes.

Then create (or later reset) the first platform admin with a one-off task.
Use a password of letters and digits only, so no shell quoting can alter it:

```bash
C=$(aws ecs list-clusters --query "clusterArns[?contains(@,'Ledgerax-staging-App')]|[0]" --output text)
SV=$(aws ecs list-services --cluster $C --query 'serviceArns[0]' --output text)
NET=$(aws ecs describe-services --cluster $C --services $SV --query 'services[0].networkConfiguration' --output json)
TD=$(aws ecs describe-services --cluster $C --services $SV --query 'services[0].taskDefinition' --output text)
cat > /tmp/ov.json <<'JSON'
{"containerOverrides":[{"name":"web",
  "command":["python","manage.py","ensure_admin","--email","you@example.com"],
  "environment":[{"name":"ADMIN_PASSWORD","value":"LettersAndDigits2026"}]}]}
JSON
aws ecs run-task --cluster $C --task-definition $TD --launch-type FARGATE \
  --network-configuration "$NET" --overrides file:///tmp/ov.json --query 'tasks[0].taskArn' --output text
```

Change the password from the admin console after signing in: the override is
visible in the task's details.

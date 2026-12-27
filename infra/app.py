#!/usr/bin/env python3
"""CDK entry point: builds the stacks for every environment in cdk.json.

Examples:
    cdk deploy Ledgerax-GithubOidc-staging              # once per account, by hand
    cdk deploy Ledgerax-Ecr                             # once, by hand
    cdk deploy "Ledgerax-staging-*" -c imageTag=<sha>   # from GitHub Actions
"""

from __future__ import annotations

import aws_cdk as cdk
from ledgerax_infra.app_stack import AppStack
from ledgerax_infra.config import load
from ledgerax_infra.data_stack import DataStack
from ledgerax_infra.ecr_stack import EcrStack
from ledgerax_infra.github_oidc_stack import GithubOidcStack
from ledgerax_infra.mail_stack import MailRuleSetStack, MailStack
from ledgerax_infra.network_stack import NetworkStack

GITHUB_ENVIRONMENTS = {"staging": "staging", "prod": "production"}

app = cdk.App()
cfg = load(app.node.try_get_context("ledgerax"))
image_tag = app.node.try_get_context("imageTag") or "synth-only"

EcrStack(
    app,
    "Ledgerax-Ecr",
    pull_accounts=[e.account for e in cfg.environments.values()],
    env=cdk.Environment(account=cfg.ecr_account, region=cfg.region),
)

oidc_done: set[str] = set()
rule_sets: dict[tuple[str, str], MailRuleSetStack] = {}
for name, env_cfg in cfg.environments.items():
    aws_env = cdk.Environment(account=env_cfg.account, region=env_cfg.region)
    github_envs = [
        GITHUB_ENVIRONMENTS[n] for n, e in cfg.environments.items() if e.account == env_cfg.account
    ]
    if env_cfg.account not in oidc_done:
        GithubOidcStack(
            app,
            f"Ledgerax-GithubOidc-{name}",
            github_repo=cfg.github_repo,
            github_owner_id=cfg.github_owner_id,
            github_repo_id=cfg.github_repo_id,
            github_environments=github_envs,
            env=aws_env,
        )
        oidc_done.add(env_cfg.account)
    network = NetworkStack(app, f"Ledgerax-{name}-Network", env_cfg=env_cfg, env=aws_env)
    data = DataStack(app, f"Ledgerax-{name}-Data", env_cfg=env_cfg, vpc=network.vpc, env=aws_env)
    mail: MailStack | None = None
    if env_cfg.inbound_domain:
        place = (env_cfg.account, env_cfg.region)
        if place not in rule_sets:
            # Shared by the environments of an account; cdk deploys it along with the Mail stack.
            suffix = f"-{env_cfg.account}" if rule_sets else ""
            rule_sets[place] = MailRuleSetStack(app, f"Ledgerax-MailRules{suffix}", env=aws_env)
        mail = MailStack(app, f"Ledgerax-{name}-Mail", env_cfg=env_cfg, env=aws_env)
        mail.add_stack_dependency(rule_sets[place])
    app_stack = AppStack(
        app,
        f"Ledgerax-{name}-App",
        env_cfg=env_cfg,
        vpc=network.vpc,
        task_subnets=network.task_subnets,
        data=data,
        ecr_account=cfg.ecr_account,
        image_tag=image_tag,
        inbound_secret=mail.secret if mail else None,
        env=aws_env,
    )
    if env_cfg.name == "prod" and env_cfg.auth_mode != "cognito":
        cdk.Annotations.of(app_stack).add_warning(
            "prod uses local password sign-in: "
            "set domain + certificate_arn to enable Cognito with MFA"
        )
    for stack in [network, data, app_stack, *([mail] if mail else [])]:
        cdk.Tags.of(stack).add("project", "ledgerax")
        cdk.Tags.of(stack).add("environment", name)

app.synth()

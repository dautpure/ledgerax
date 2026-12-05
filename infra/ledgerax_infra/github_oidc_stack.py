"""GitHub Actions -> AWS through OpenID Connect (no stored AWS keys)."""

from __future__ import annotations

from aws_cdk import CfnOutput, Stack
from aws_cdk import aws_iam as iam
from constructs import Construct


class GithubOidcStack(Stack):
    """OIDC provider plus the role GitHub Actions assumes to deploy one environment.

    The role trusts only this repository, and only jobs running in the
    matching GitHub Environment (``staging`` or ``production``), so a pull
    request from a branch cannot deploy. It may assume the CDK bootstrap roles
    (to run ``cdk deploy``) and push images to the ``ledgerax`` repository.
    Deploy once per AWS account, by hand, with admin credentials.
    """

    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        *,
        github_repo: str,
        github_owner_id: str,
        github_repo_id: str,
        github_environments: list[str],
        create_provider: bool = True,
        **kwargs: object,
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)  # type: ignore[arg-type]
        provider_arn = (
            f"arn:aws:iam::{self.account}:oidc-provider/token.actions.githubusercontent.com"
        )
        if create_provider:
            provider = iam.OpenIdConnectProvider(
                self,
                "GithubProvider",
                url="https://token.actions.githubusercontent.com",
                client_ids=["sts.amazonaws.com"],
            )
            provider_arn = provider.open_id_connect_provider_arn
        owner, name = github_repo.split("/")
        immutable = f"{owner}@{github_owner_id}/{name}@{github_repo_id}"
        # Accept the classic and the immutable (GitHub, 2026) subject formats.
        subjects = [
            f"repo:{repo}:environment:{env}"
            for repo in (github_repo, immutable)
            for env in github_environments
        ]
        role = iam.Role(
            self,
            "DeployRole",
            role_name="ledgerax-github-deploy",
            description=f"Assumed by GitHub Actions in {github_repo} to deploy Ledgerax",
            assumed_by=iam.FederatedPrincipal(
                provider_arn,
                conditions={
                    "StringEquals": {
                        "token.actions.githubusercontent.com:aud": "sts.amazonaws.com"
                    },
                    "StringLike": {"token.actions.githubusercontent.com:sub": subjects},
                },
                assume_role_action="sts:AssumeRoleWithWebIdentity",
            ),
        )
        role.add_to_policy(
            iam.PolicyStatement(
                sid="AssumeCdkBootstrapRoles",
                actions=["sts:AssumeRole"],
                resources=[f"arn:aws:iam::{self.account}:role/cdk-hnb659fds-*"],
            )
        )
        role.add_to_policy(
            iam.PolicyStatement(
                sid="EcrLogin", actions=["ecr:GetAuthorizationToken"], resources=["*"]
            )
        )
        role.add_to_policy(
            iam.PolicyStatement(
                sid="EcrPush",
                actions=[
                    "ecr:CompleteLayerUpload",
                    "ecr:InitiateLayerUpload",
                    "ecr:PutImage",
                    "ecr:UploadLayerPart",
                ],
                resources=[f"arn:aws:ecr:*:{self.account}:repository/ledgerax"],
            )
        )
        role.add_to_policy(
            iam.PolicyStatement(
                sid="EcrRead",
                # Any account: prod checks the shared repository in the ECR account.
                actions=[
                    "ecr:BatchCheckLayerAvailability",
                    "ecr:BatchGetImage",
                    "ecr:DescribeImages",
                    "ecr:GetDownloadUrlForLayer",
                ],
                resources=["arn:aws:ecr:*:*:repository/ledgerax"],
            )
        )
        role.add_to_policy(
            iam.PolicyStatement(
                sid="ReadDeployState",
                actions=["ecs:DescribeServices", "cloudformation:DescribeStacks"],
                resources=["*"],
            )
        )
        CfnOutput(self, "DeployRoleArn", value=role.role_arn)

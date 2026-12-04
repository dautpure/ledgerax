"""Shared container registry: one image per git SHA, promoted to prod unchanged."""

from __future__ import annotations

from aws_cdk import Duration, RemovalPolicy, Stack
from aws_cdk import aws_ecr as ecr
from aws_cdk import aws_iam as iam
from constructs import Construct


class EcrStack(Stack):
    """The ``ledgerax`` ECR repository with immutable tags.

    Tags are immutable so an image tag (the git SHA) always means the same
    bytes, which is what makes rollback by tag safe.
    """

    def __init__(
        self, scope: Construct, construct_id: str, *, pull_accounts: list[str], **kwargs: object
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)  # type: ignore[arg-type]
        self.repository = ecr.Repository(
            self,
            "Repository",
            repository_name="ledgerax",
            image_tag_mutability=ecr.TagMutability.IMMUTABLE,
            image_scan_on_push=True,
            removal_policy=RemovalPolicy.RETAIN,
            lifecycle_rules=[
                ecr.LifecycleRule(
                    description="Remove untagged layers after 14 days",
                    tag_status=ecr.TagStatus.UNTAGGED,
                    max_image_age=Duration.days(14),
                ),
                ecr.LifecycleRule(
                    description="Keep the last 300 images (rollback window)",
                    tag_status=ecr.TagStatus.ANY,
                    max_image_count=300,
                ),
            ],
        )
        others = sorted({a for a in pull_accounts if a != self.account})
        if others:
            self.repository.add_to_resource_policy(
                iam.PolicyStatement(
                    sid="CrossAccountPull",
                    principals=[iam.AccountPrincipal(a) for a in others],
                    actions=[
                        "ecr:BatchGetImage",
                        "ecr:GetDownloadUrlForLayer",
                        "ecr:BatchCheckLayerAvailability",
                        "ecr:DescribeImages",
                    ],
                )
            )

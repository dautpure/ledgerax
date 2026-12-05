"""VPC with public, private and isolated subnets in two availability zones."""

from __future__ import annotations

from aws_cdk import Stack
from aws_cdk import aws_ec2 as ec2
from constructs import Construct

from ledgerax_infra.config import EnvConfig


class NetworkStack(Stack):
    """Networking for one environment.

    * public: the load balancer;
    * private (with NAT): the Fargate tasks;
    * isolated (no internet): the database.

    STAGING ONLY, NEVER FOR PRODUCTION: with ``tasks_in_public_subnets`` the
    Fargate tasks run in the public subnets instead, there is no NAT gateway,
    and the ``app`` subnets stay in place without an internet route (so their
    ids, the database subnets and the database do not change). See
    ``docs/operations/staging-without-nat.md``.

    Attributes:
        vpc: The VPC.
        task_subnets: Where the Fargate tasks (web and daily jobs) run.
    """

    def __init__(
        self, scope: Construct, construct_id: str, *, env_cfg: EnvConfig, **kwargs: object
    ) -> None:
        self._azs = [f"{env_cfg.region}a", f"{env_cfg.region}b"]
        super().__init__(scope, construct_id, **kwargs)  # type: ignore[arg-type]
        public_tasks = env_cfg.tasks_in_public_subnets
        self.vpc = ec2.Vpc(
            self,
            "Vpc",
            availability_zones=self._azs,
            nat_gateways=env_cfg.nat_gateways,
            subnet_configuration=[
                ec2.SubnetConfiguration(
                    name="public", subnet_type=ec2.SubnetType.PUBLIC, cidr_mask=24
                ),
                ec2.SubnetConfiguration(
                    name="app",
                    # Without NAT the app subnets have no way out, so CDK must see them
                    # as isolated. Same name and CIDR, so the subnets are not replaced.
                    subnet_type=ec2.SubnetType.PRIVATE_ISOLATED
                    if public_tasks
                    else ec2.SubnetType.PRIVATE_WITH_EGRESS,
                    cidr_mask=22,
                ),
                ec2.SubnetConfiguration(
                    name="data", subnet_type=ec2.SubnetType.PRIVATE_ISOLATED, cidr_mask=24
                ),
            ],
        )
        self.vpc.add_gateway_endpoint("S3Endpoint", service=ec2.GatewayVpcEndpointAwsService.S3)
        if public_tasks:
            # STAGING ONLY. Tasks get a public IP and reach ECR, Secrets Manager,
            # CloudWatch Logs and SES through the internet gateway. Their security
            # group still only accepts the load balancer (see AppStack).
            self.task_subnets = ec2.SubnetSelection(subnet_type=ec2.SubnetType.PUBLIC)
            # Keep exporting the old task subnet ids for one deploy: the App stack
            # that is live before this change still imports them, and CloudFormation
            # refuses to drop an export that is in use. Safe to remove afterwards.
            for subnet in self.vpc.select_subnets(subnet_group_name="app").subnets:
                self.export_value(subnet.subnet_id)
        else:
            self.task_subnets = ec2.SubnetSelection(subnet_type=ec2.SubnetType.PRIVATE_WITH_EGRESS)

    @property
    def availability_zones(self) -> list[str]:
        """Fixed AZs, so ``cdk synth`` needs no AWS credentials (CI runs it on every PR).

        Returns:
            The two availability zones used by the VPC.
        """
        return self._azs

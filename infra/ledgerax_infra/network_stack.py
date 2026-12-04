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
    """

    def __init__(
        self, scope: Construct, construct_id: str, *, env_cfg: EnvConfig, **kwargs: object
    ) -> None:
        self._azs = [f"{env_cfg.region}a", f"{env_cfg.region}b"]
        super().__init__(scope, construct_id, **kwargs)  # type: ignore[arg-type]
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
                    name="app", subnet_type=ec2.SubnetType.PRIVATE_WITH_EGRESS, cidr_mask=22
                ),
                ec2.SubnetConfiguration(
                    name="data", subnet_type=ec2.SubnetType.PRIVATE_ISOLATED, cidr_mask=24
                ),
            ],
        )
        self.vpc.add_gateway_endpoint("S3Endpoint", service=ec2.GatewayVpcEndpointAwsService.S3)

    @property
    def availability_zones(self) -> list[str]:
        """Fixed AZs, so ``cdk synth`` needs no AWS credentials (CI runs it on every PR).

        Returns:
            The two availability zones used by the VPC.
        """
        return self._azs

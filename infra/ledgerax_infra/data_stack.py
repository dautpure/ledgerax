"""PostgreSQL database and the documents bucket (7-year Object Lock)."""

from __future__ import annotations

from aws_cdk import Duration, RemovalPolicy, Stack
from aws_cdk import aws_ec2 as ec2
from aws_cdk import aws_rds as rds
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_secretsmanager as sm
from constructs import Construct

from ledgerax_infra.config import EnvConfig

DB_NAME = "ledgerax"
APP_DB_USER = "ledgerax_app"


class DataStack(Stack):
    """Stateful resources for one environment. Deleting the stack keeps them.

    Attributes:
        database: The RDS PostgreSQL instance.
        db_security_group: Security group the app must be allowed through.
        app_db_secret: Credentials for the restricted runtime role (subject to
            row-level security); the master secret is only used to migrate.
        documents_bucket: Receipts, invoices and resolutions, under Object Lock
            with a default 7-year retention (Dutch bookkeeping retention period).
    """

    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        *,
        env_cfg: EnvConfig,
        vpc: ec2.IVpc,
        **kwargs: object,
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)  # type: ignore[arg-type]
        prod = env_cfg.name == "prod"
        self.db_security_group = ec2.SecurityGroup(
            self, "DbSg", vpc=vpc, description="Ledgerax Postgres"
        )
        self.database = rds.DatabaseInstance(
            self,
            "Postgres",
            engine=rds.DatabaseInstanceEngine.postgres(version=rds.PostgresEngineVersion.VER_16),
            instance_type=ec2.InstanceType(env_cfg.db_instance),
            vpc=vpc,
            # By name, not type: on staging without NAT the "app" subnets are also
            # isolated, and the database must stay in exactly the "data" subnets.
            vpc_subnets=ec2.SubnetSelection(subnet_group_name="data"),
            security_groups=[self.db_security_group],
            database_name=DB_NAME,
            credentials=rds.Credentials.from_generated_secret("ledgerax_owner"),
            multi_az=env_cfg.multi_az,
            allocated_storage=20,
            max_allocated_storage=200,
            storage_encrypted=True,
            backup_retention=Duration.days(35 if prod else 7),
            deletion_protection=prod,
            removal_policy=RemovalPolicy.SNAPSHOT,
            enable_performance_insights=True,
            auto_minor_version_upgrade=True,
            cloudwatch_logs_exports=["postgresql"],
        )
        self.master_secret = self.database.secret
        self.app_db_secret = sm.Secret(
            self,
            "AppDbSecret",
            description="Ledgerax runtime DB role (no BYPASSRLS)",
            generate_secret_string=sm.SecretStringGenerator(
                secret_string_template=f'{{"username": "{APP_DB_USER}"}}',
                generate_string_key="password",
                exclude_punctuation=True,
                password_length=40,
            ),
        )
        self.documents_bucket = s3.Bucket(
            self,
            "Documents",
            object_lock_enabled=True,
            object_lock_default_retention=(
                s3.ObjectLockRetention.compliance(Duration.days(7 * 365 + 2))
                if env_cfg.object_lock_mode == "COMPLIANCE"
                else s3.ObjectLockRetention.governance(Duration.days(7 * 365 + 2))
            ),
            versioned=True,
            encryption=s3.BucketEncryption.S3_MANAGED,
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            enforce_ssl=True,
            removal_policy=RemovalPolicy.RETAIN,
        )

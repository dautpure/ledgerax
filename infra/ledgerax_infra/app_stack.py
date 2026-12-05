"""ECS Fargate service behind an Application Load Balancer, plus Cognito sign-in."""

from __future__ import annotations

from aws_cdk import CfnOutput, Duration, RemovalPolicy, SecretValue, Stack
from aws_cdk import aws_applicationautoscaling as appscaling
from aws_cdk import aws_certificatemanager as acm
from aws_cdk import aws_cognito as cognito
from aws_cdk import aws_ec2 as ec2
from aws_cdk import aws_ecr as ecr
from aws_cdk import aws_ecs as ecs
from aws_cdk import aws_ecs_patterns as patterns
from aws_cdk import aws_elasticloadbalancingv2 as elbv2
from aws_cdk import aws_logs as logs
from aws_cdk import aws_secretsmanager as sm
from constructs import Construct

from ledgerax_infra.config import EnvConfig
from ledgerax_infra.data_stack import APP_DB_USER, DB_NAME, DataStack


class AppStack(Stack):
    """The running application for one environment.

    Every task has two containers: ``migrate`` runs ``manage.py
    migrate_locked`` (advisory-locked, so concurrent tasks are safe) and exits;
    ``web`` starts only after it succeeds. A scheduled task runs the daily
    jobs (compliance reminders at 06:00 UTC) with the web container's
    settings and database login. The image tag is the git SHA passed
    as ``-c imageTag=<sha>``, so deploying an older tag is a rollback. The ECS
    deployment circuit breaker rolls back automatically when the new tasks
    fail their health checks.
    """

    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        *,
        env_cfg: EnvConfig,
        vpc: ec2.IVpc,
        task_subnets: ec2.SubnetSelection,
        data: DataStack,
        ecr_account: str,
        image_tag: str,
        **kwargs: object,
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)  # type: ignore[arg-type]
        prod = env_cfg.name == "prod"
        cluster = ecs.Cluster(
            self, "Cluster", vpc=vpc, container_insights_v2=ecs.ContainerInsights.ENABLED
        )
        repo = ecr.Repository.from_repository_attributes(
            self,
            "Repo",
            repository_arn=f"arn:aws:ecr:{env_cfg.region}:{ecr_account}:repository/ledgerax",
            repository_name="ledgerax",
        )
        image = ecs.ContainerImage.from_ecr_repository(repo, tag=image_tag)
        django_secret = sm.Secret(
            self,
            "DjangoSecretKey",
            generate_secret_string=sm.SecretStringGenerator(
                password_length=64, exclude_punctuation=True
            ),
        )
        log_group = logs.LogGroup(
            self,
            "Logs",
            retention=logs.RetentionDays.ONE_YEAR if prod else logs.RetentionDays.THREE_MONTHS,
            # Kept even if a failed first deploy rolls the stack back, so the cause stays readable.
            removal_policy=RemovalPolicy.RETAIN,
        )

        task = ecs.FargateTaskDefinition(
            self,
            "Task",
            cpu=env_cfg.cpu,
            memory_limit_mib=env_cfg.memory,
            runtime_platform=ecs.RuntimePlatform(cpu_architecture=ecs.CpuArchitecture.X86_64),
        )
        data.documents_bucket.grant_read_write(task.task_role)

        base_env = {
            "DJANGO_SETTINGS_MODULE": f"config.settings.{'prod' if prod else 'staging'}",
            "LEDGERAX_VERSION": image_tag,
            "LEDGERAX_AUTH_MODE": env_cfg.auth_mode,
            "LEDGERAX_DEMO_TOOLS_ENABLED": "true" if env_cfg.demo_tools else "false",
            "DB_HOST": data.database.db_instance_endpoint_address,
            "DB_PORT": data.database.db_instance_endpoint_port,
            "DB_NAME": DB_NAME,
            "DOCUMENTS_BUCKET": data.documents_bucket.bucket_name,
            "AWS_REGION": env_cfg.region,
        }
        common_secrets = {"DJANGO_SECRET_KEY": ecs.Secret.from_secrets_manager(django_secret)}
        assert data.master_secret is not None

        migrate = task.add_container(
            "migrate",
            image=image,
            essential=False,
            command=["python", "manage.py", "migrate_locked"],
            environment={**base_env, "APP_DB_USER": APP_DB_USER},
            secrets={
                **common_secrets,
                "DB_USER": ecs.Secret.from_secrets_manager(data.master_secret, "username"),
                "DB_PASSWORD": ecs.Secret.from_secrets_manager(data.master_secret, "password"),
                "APP_DB_PASSWORD": ecs.Secret.from_secrets_manager(data.app_db_secret, "password"),
            },
            logging=ecs.LogDriver.aws_logs(stream_prefix="migrate", log_group=log_group),
        )

        web_env = dict(base_env)
        web_secrets = {
            **common_secrets,
            "DB_USER": ecs.Secret.from_secrets_manager(data.app_db_secret, "username"),
            "DB_PASSWORD": ecs.Secret.from_secrets_manager(data.app_db_secret, "password"),
        }
        if env_cfg.auth_mode == "cognito":
            web_env, web_secrets = self._cognito(env_cfg, web_env, web_secrets)

        web = task.add_container(
            "web",
            image=image,
            essential=True,
            environment=web_env,
            secrets=web_secrets,
            port_mappings=[ecs.PortMapping(container_port=8000)],
            logging=ecs.LogDriver.aws_logs(stream_prefix="web", log_group=log_group),
        )
        web.add_container_dependencies(
            ecs.ContainerDependency(
                container=migrate, condition=ecs.ContainerDependencyCondition.SUCCESS
            )
        )

        certificate = (
            acm.Certificate.from_certificate_arn(self, "Cert", env_cfg.certificate_arn)
            if env_cfg.https and env_cfg.certificate_arn
            else None
        )
        service = patterns.ApplicationLoadBalancedFargateService(
            self,
            "Service",
            cluster=cluster,
            task_definition=task,
            desired_count=env_cfg.desired_count,
            public_load_balancer=True,
            task_subnets=task_subnets,
            # STAGING ONLY (tasks_in_public_subnets): a public IP replaces the NAT
            # gateway. Inbound is still only the load balancer's security group.
            assign_public_ip=task_subnets.subnet_type == ec2.SubnetType.PUBLIC,
            certificate=certificate,
            protocol=elbv2.ApplicationProtocol.HTTPS
            if certificate
            else elbv2.ApplicationProtocol.HTTP,
            redirect_http=bool(certificate),
            circuit_breaker=ecs.DeploymentCircuitBreaker(enable=True, rollback=True),
            min_healthy_percent=100,
            max_healthy_percent=200,
            health_check_grace_period=Duration.seconds(120),
        )
        service.target_group.configure_health_check(
            path="/healthz", healthy_http_codes="200", interval=Duration.seconds(15)
        )
        service.target_group.set_attribute("deregistration_delay.timeout_seconds", "30")
        # Defined here (not in DataStack) so the dependency only goes App -> Data.
        for i, sg in enumerate(service.service.connections.security_groups):
            ec2.CfnSecurityGroupIngress(
                self,
                f"DbFromApp{i}",
                group_id=data.db_security_group.security_group_id,
                source_security_group_id=sg.security_group_id,
                ip_protocol="tcp",
                from_port=5432,
                to_port=5432,
                description="Ledgerax Fargate tasks to Postgres",
            )

        host = env_cfg.domain if env_cfg.https else service.load_balancer.load_balancer_dns_name
        scheme = "https" if env_cfg.https else "http"
        for container in (migrate, web):
            container.add_environment("DJANGO_ALLOWED_HOSTS", str(host))
            container.add_environment("DJANGO_CSRF_TRUSTED_ORIGINS", f"{scheme}://{host}")
            container.add_environment(
                "DJANGO_SECURE_SSL_REDIRECT", "true" if env_cfg.https else "false"
            )

        site_url = f"{scheme}://{host}"
        web.add_environment("LEDGERAX_SITE_URL", site_url)
        self._daily_jobs(
            cluster, image, web_env, web_secrets, log_group, data, task_subnets, str(host), site_url
        )

        CfnOutput(self, "AppUrl", value=f"{scheme}://{host}")
        CfnOutput(self, "ImageTag", value=image_tag)

    def _daily_jobs(
        self,
        cluster: ecs.Cluster,
        image: ecs.ContainerImage,
        env: dict[str, str],
        secrets: dict[str, ecs.Secret],
        log_group: logs.LogGroup,
        data: DataStack,
        task_subnets: ec2.SubnetSelection,
        host: str,
        site_url: str,
    ) -> None:
        """Run ``send_compliance_reminders`` every day at 06:00 UTC on Fargate.

        Args:
            cluster: The ECS cluster.
            image: The app image (same tag as the web service).
            env: The web container's environment.
            secrets: The web container's secrets (app database login).
            log_group: Where the job logs.
            data: The data stack (database security group).
            task_subnets: Where the task runs; in public subnets it gets a
                public IP (staging only).
            host: Public host name, for Django's allowed hosts.
            site_url: Public address, for links in the e-mails.
        """
        task = ecs.FargateTaskDefinition(
            self,
            "JobsTask",
            cpu=256,
            memory_limit_mib=512,
            runtime_platform=ecs.RuntimePlatform(cpu_architecture=ecs.CpuArchitecture.X86_64),
        )
        task.add_container(
            "reminders",
            image=image,
            command=["python", "manage.py", "send_compliance_reminders"],
            environment={**env, "DJANGO_ALLOWED_HOSTS": host, "LEDGERAX_SITE_URL": site_url},
            secrets=secrets,
            logging=ecs.LogDriver.aws_logs(stream_prefix="jobs", log_group=log_group),
        )
        sg = ec2.SecurityGroup(
            self, "JobsSecurityGroup", vpc=cluster.vpc, description="Ledgerax daily jobs"
        )
        ec2.CfnSecurityGroupIngress(
            self,
            "DbFromJobs",
            group_id=data.db_security_group.security_group_id,
            source_security_group_id=sg.security_group_id,
            ip_protocol="tcp",
            from_port=5432,
            to_port=5432,
            description="Ledgerax daily jobs to Postgres",
        )
        patterns.ScheduledFargateTask(
            self,
            "DailyReminders",
            cluster=cluster,
            scheduled_fargate_task_definition_options=patterns.ScheduledFargateTaskDefinitionOptions(
                task_definition=task
            ),
            schedule=appscaling.Schedule.cron(minute="0", hour="6"),
            subnet_selection=task_subnets,
            security_groups=[sg],
        )

    def _cognito(
        self, env_cfg: EnvConfig, env: dict[str, str], secrets: dict[str, ecs.Secret]
    ) -> tuple[dict[str, str], dict[str, ecs.Secret]]:
        """Create the Cognito user pool (MFA required) and wire it into the web container.

        Args:
            env_cfg: Environment settings; must have a domain.
            env: Container environment to extend.
            secrets: Container secrets to extend.

        Returns:
            The extended environment and secrets.
        """
        pool = cognito.UserPool(
            self,
            "UserPool",
            user_pool_name=f"ledgerax-{env_cfg.name}",
            self_sign_up_enabled=False,
            sign_in_aliases=cognito.SignInAliases(email=True),
            auto_verify=cognito.AutoVerifiedAttrs(email=True),
            mfa=cognito.Mfa.REQUIRED,
            mfa_second_factor=cognito.MfaSecondFactor(otp=True, sms=False),
            password_policy=cognito.PasswordPolicy(min_length=12),
            account_recovery=cognito.AccountRecovery.EMAIL_ONLY,
            removal_policy=RemovalPolicy.RETAIN,
        )
        domain = pool.add_domain(
            "Domain",
            cognito_domain=cognito.CognitoDomainOptions(
                domain_prefix=f"ledgerax-{env_cfg.name}-{self.account}"
            ),
        )
        client = pool.add_client(
            "WebClient",
            generate_secret=True,
            o_auth=cognito.OAuthSettings(
                flows=cognito.OAuthFlows(authorization_code_grant=True),
                scopes=[
                    cognito.OAuthScope.OPENID,
                    cognito.OAuthScope.EMAIL,
                    cognito.OAuthScope.PROFILE,
                ],
                callback_urls=[f"https://{env_cfg.domain}/oidc/callback/"],
                logout_urls=[f"https://{env_cfg.domain}/"],
            ),
            prevent_user_existence_errors=True,
        )
        client_secret = sm.Secret(
            self,
            "CognitoClientSecret",
            secret_string_value=SecretValue.unsafe_plain_text(
                client.user_pool_client_secret.unsafe_unwrap()
            ),
        )
        env = {
            **env,
            "COGNITO_DOMAIN": domain.base_url(),
            "COGNITO_ISSUER": f"https://cognito-idp.{env_cfg.region}.amazonaws.com/{pool.user_pool_id}",
            "COGNITO_CLIENT_ID": client.user_pool_client_id,
        }
        secrets = {
            **secrets,
            "COGNITO_CLIENT_SECRET": ecs.Secret.from_secrets_manager(client_secret),
        }
        CfnOutput(self, "UserPoolId", value=pool.user_pool_id)
        return env, secrets

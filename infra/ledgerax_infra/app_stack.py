"""ECS Fargate service behind an Application Load Balancer, plus Cognito sign-in."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import jsii
from aws_cdk import (
    BundlingOptions,
    CfnOutput,
    CustomResource,
    Duration,
    Fn,
    ILocalBundling,
    RemovalPolicy,
    SecretValue,
    Stack,
)
from aws_cdk import aws_applicationautoscaling as appscaling
from aws_cdk import aws_certificatemanager as acm
from aws_cdk import aws_cloudfront as cloudfront
from aws_cdk import aws_cloudfront_origins as origins
from aws_cdk import aws_cognito as cognito
from aws_cdk import aws_ec2 as ec2
from aws_cdk import aws_ecr as ecr
from aws_cdk import aws_ecs as ecs
from aws_cdk import aws_ecs_patterns as patterns
from aws_cdk import aws_elasticloadbalancingv2 as elbv2
from aws_cdk import aws_events as events
from aws_cdk import aws_events_targets as targets
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk import aws_secretsmanager as sm
from aws_cdk import custom_resources as cr
from constructs import Construct

from ledgerax_infra.config import RECEIPT_AI_MODELS, EnvConfig
from ledgerax_infra.data_stack import APP_DB_USER, DB_NAME, DataStack
from ledgerax_infra.mail_stack import configuration_set

APP_PORT = 8000
POWER_CODE = Path(__file__).parent / "staging_power"
#: Log line the app writes for signed-in requests (see ActivitySignalMiddleware).
ACTIVITY_MARKER = "LEDGERAX_ACTIVITY"
#: Staging domain: path prefix of the Wake/Sleep page (see staging_power/handler.py).
EDGE_PREFIX = "/_staging"
#: Staging domain: header CloudFront sets so the app knows the viewer used HTTPS.
#: (CloudFront may not set X-Forwarded-Proto itself.)
EDGE_PROTO_HEADER = "HTTP_X_LEDGERAX_PROTO"
#: AWS-managed prefix list of CloudFront's addresses towards origins.
CLOUDFRONT_PREFIX_LIST = "com.amazonaws.global.cloudfront.origin-facing"


@jsii.implements(ILocalBundling)
class _PipBundling:
    """Bundle the power function with its ``requirements.txt`` using local pip.

    Wheels are picked for the Lambda platform (Linux x86_64, Python 3.13), so
    this works on any machine with pip, without Docker. Falls back to Docker
    (the Lambda build image) if pip fails.
    """

    def try_bundle(self, output_dir: str, *, image: object, **_kwargs: object) -> bool:
        """Install the requirements and copy the code into ``output_dir``.

        Args:
            output_dir: Asset output directory.
            image: The Docker image CDK would use otherwise (unused).
            **_kwargs: Other bundling options (unused).

        Returns:
            True when bundled; False to let CDK use Docker.
        """
        cmd = [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--quiet",
            "--disable-pip-version-check",
            "--requirement",
            str(POWER_CODE / "requirements.txt"),
            "--target",
            output_dir,
            "--platform",
            "manylinux2014_x86_64",
            "--implementation",
            "cp",
            "--python-version",
            "3.13",
            "--only-binary=:all:",
        ]
        if subprocess.run(cmd, check=False).returncode != 0:
            return False
        for item in POWER_CODE.iterdir():
            if item.suffix in (".py", ".js"):
                shutil.copy(item, output_dir)
        return True


def _power_code(bundled: bool) -> lambda_.Code:
    """Return the power function's code asset.

    Args:
        bundled: Include ``requirements.txt`` (boto3 with the AWS CRT, needed
            to write the CloudFront KeyValueStore of the staging domain).

    Returns:
        The code asset.
    """
    if not bundled:
        return lambda_.Code.from_asset(str(POWER_CODE))
    return lambda_.Code.from_asset(
        str(POWER_CODE),
        bundling=BundlingOptions(
            image=lambda_.Runtime.PYTHON_3_13.bundling_image,
            local=_PipBundling(),
            command=[
                "bash",
                "-c",
                "pip install -r requirements.txt -t /asset-output && cp *.py *.js /asset-output/",
            ],
        ),
    )


class AppStack(Stack):
    """The running application for one environment.

    Every task has two containers: ``migrate`` runs ``manage.py
    migrate_locked`` (advisory-locked, so concurrent tasks are safe) and exits;
    ``web`` starts only after it succeeds. A scheduled task runs the daily
    jobs (recurring invoices and compliance reminders at 06:00 UTC) with the web container's
    settings and database login. The image tag is the git SHA passed
    as ``-c imageTag=<sha>``, so deploying an older tag is a rollback. The ECS
    deployment circuit breaker rolls back automatically when the new tasks
    fail their health checks.

    STAGING ONLY (``load_balancer`` false, ``sleep_when_idle``): no load
    balancer; each web task serves the app on its own public address, and the
    staging link (a Lambda function URL) wakes staging and redirects there.
    See ``docs/operations/staging-sleep.md``.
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
        inbound_secret: sm.ISecret | None = None,
        **kwargs: object,
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)  # type: ignore[arg-type]
        prod = env_cfg.name == "prod"
        cluster = ecs.Cluster(
            self,
            "Cluster",
            vpc=vpc,
            # Container Insights is billed per metric; staging does without it.
            container_insights_v2=ecs.ContainerInsights.ENABLED
            if prod
            else ecs.ContainerInsights.DISABLED,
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
        # Receipt inbox: photos and PDFs are read by Claude on Amazon Bedrock in
        # this account. The EU profile picks an EU region per request, so the role
        # may use the models in any region, but only through those profiles. Each model
        # must be used once in the console first: docs/operations/receipt-reading.md.
        profile_arns = [
            self.format_arn(
                service="bedrock", resource="inference-profile", resource_name=f"eu.{model}"
            )
            for model in RECEIPT_AI_MODELS
        ]
        task.task_role.add_to_principal_policy(
            iam.PolicyStatement(actions=["bedrock:InvokeModel"], resources=profile_arns)
        )
        task.task_role.add_to_principal_policy(
            iam.PolicyStatement(
                actions=["bedrock:InvokeModel"],
                resources=[
                    f"arn:{self.partition}:bedrock:*::foundation-model/{model}"
                    for model in RECEIPT_AI_MODELS
                ],
                conditions={"StringEquals": {"bedrock:InferenceProfileArn": profile_arns}},
            )
        )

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
            "LEDGERAX_RECEIPT_AI": "bedrock",
            "LEDGERAX_RECEIPT_AI_REGION": env_cfg.region,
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
        if inbound_secret is not None:
            # Receipts by e-mail: the mail receiver (MailStack) signs its calls with this.
            web_env["LEDGERAX_INBOUND_EMAIL_DOMAIN"] = str(env_cfg.inbound_domain)
            web_secrets["LEDGERAX_INBOUND_EMAIL_SECRET"] = ecs.Secret.from_secrets_manager(
                inbound_secret
            )
        if env_cfg.sending_domain:
            self._customer_email(env_cfg, task, web_env)
        if env_cfg.auth_mode == "cognito":
            web_env, web_secrets = self._cognito(env_cfg, web_env, web_secrets)

        web = task.add_container(
            "web",
            image=image,
            essential=True,
            environment=web_env,
            secrets=web_secrets,
            port_mappings=[ecs.PortMapping(container_port=APP_PORT)],
            logging=ecs.LogDriver.aws_logs(stream_prefix="web", log_group=log_group),
            # Without a load balancer, ECS itself must know when a task is healthy
            # (deployment circuit breaker, and the staging link's redirect).
            health_check=None
            if env_cfg.load_balancer
            else ecs.HealthCheck(
                command=[
                    "CMD-SHELL",
                    'python -c "import urllib.request,sys; sys.exit(0 if urllib.request'
                    f".urlopen('http://127.0.0.1:{APP_PORT}/healthz', timeout=4).status == 200"
                    ' else 1)"',
                ],
                interval=Duration.seconds(15),
                timeout=Duration.seconds(5),
                retries=3,
                start_period=Duration.seconds(60),
            ),
        )
        web.add_container_dependencies(
            ecs.ContainerDependency(
                container=migrate, condition=ecs.ContainerDependencyCondition.SUCCESS
            )
        )

        if not env_cfg.load_balancer:
            self._without_load_balancer(
                env_cfg,
                cluster,
                task,
                migrate,
                web,
                image,
                web_env,
                web_secrets,
                log_group,
                data,
                task_subnets,
                image_tag,
            )
            return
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

    def _without_load_balancer(
        self,
        env_cfg: EnvConfig,
        cluster: ecs.Cluster,
        task: ecs.FargateTaskDefinition,
        migrate: ecs.ContainerDefinition,
        web: ecs.ContainerDefinition,
        image: ecs.ContainerImage,
        web_env: dict[str, str],
        web_secrets: dict[str, ecs.Secret],
        log_group: logs.LogGroup,
        data: DataStack,
        task_subnets: ec2.SubnetSelection,
        image_tag: str,
    ) -> None:
        """STAGING ONLY: run the web tasks without a load balancer, with sleep/wake.

        Each task gets a public IP and DNS name and serves plain HTTP on port
        8000. That address changes whenever a task starts, so people use the
        staging link instead, which redirects to the current task.

        Args:
            env_cfg: Environment settings (staging).
            cluster: The ECS cluster.
            task: The web task definition.
            migrate: The migrate container.
            web: The web container.
            image: The app image (for the daily jobs).
            web_env: The web container's environment (for the daily jobs).
            web_secrets: The web container's secrets (for the daily jobs).
            log_group: Where the app logs.
            data: The data stack.
            task_subnets: Public subnets.
            image_tag: Image tag being deployed.
        """
        sg = ec2.SecurityGroup(
            self, "WebSecurityGroup", vpc=cluster.vpc, description="Ledgerax staging web tasks"
        )
        if env_cfg.edge:
            # With the staging domain only CloudFront reaches the tasks.
            sg.add_ingress_rule(
                ec2.Peer.prefix_list(self._cloudfront_prefix_list()),
                ec2.Port.tcp(APP_PORT),
                "Staging app, only from CloudFront (staging domain)",
            )
        else:
            sg.add_ingress_rule(
                ec2.Peer.any_ipv4(), ec2.Port.tcp(APP_PORT), "Staging app, no load balancer"
            )
        service = ecs.FargateService(
            self,
            "WebService",
            cluster=cluster,
            task_definition=task,
            desired_count=env_cfg.desired_count,
            assign_public_ip=True,
            vpc_subnets=task_subnets,
            security_groups=[sg],
            circuit_breaker=ecs.DeploymentCircuitBreaker(enable=True, rollback=True),
            min_healthy_percent=100,
            max_healthy_percent=200,
        )
        ec2.CfnSecurityGroupIngress(
            self,
            "DbFromWeb",
            group_id=data.db_security_group.security_group_id,
            source_security_group_id=sg.security_group_id,
            ip_protocol="tcp",
            from_port=5432,
            to_port=5432,
            description="Ledgerax staging web tasks to Postgres",
        )
        if env_cfg.edge:
            # CloudFront sends every request with Host = the domain, over HTTP to the task,
            # plus a header saying the viewer used HTTPS.
            hosts = str(env_cfg.domain)
            public_url: str | None = f"https://{hosts}"
            for container in (migrate, web):
                container.add_environment("DJANGO_ALLOWED_HOSTS", hosts)
                container.add_environment("DJANGO_CSRF_TRUSTED_ORIGINS", f"https://{hosts}")
                container.add_environment("DJANGO_SECURE_SSL_REDIRECT", "true")
                container.add_environment("DJANGO_SECURE_PROXY_SSL_HEADER", EDGE_PROTO_HEADER)
        else:
            # Tasks are reached on their public EC2 DNS name, which changes per task.
            hosts = f".{env_cfg.region}.compute.amazonaws.com"
            public_url = None
            for container in (migrate, web):
                container.add_environment("DJANGO_ALLOWED_HOSTS", hosts)
                container.add_environment(
                    "DJANGO_CSRF_TRUSTED_ORIGINS", f"http://*{hosts}:{APP_PORT}"
                )
                container.add_environment("DJANGO_SECURE_SSL_REDIRECT", "false")

        kvs = (
            cloudfront.KeyValueStore(
                self, "EdgeRoute", comment="Ledgerax staging: host of the running web task"
            )
            if env_cfg.edge
            else None
        )
        url = self._staging_power(
            env_cfg, cluster, service, data, log_group, image_tag, kvs, public_url
        )
        link = url.url
        if kvs is not None and public_url:
            distribution = self._staging_edge(env_cfg, url, kvs)
            CfnOutput(
                self,
                "CloudFrontDomain",
                value=distribution.distribution_domain_name,
                description="CNAME target for the staging domain (Cloudflare: DNS only)",
            )
            # Works before the domain's DNS record exists (the deploy workflow uses it).
            CfnOutput(self, "HealthUrl", value=f"https://{distribution.distribution_domain_name}")
            CfnOutput(self, "StagingLink", value=link, description="Wake page (function URL)")
        site_url = public_url or link
        web.add_environment("LEDGERAX_SITE_URL", site_url)
        # Staging only: shows the "Sleep staging" button in the app and the admin console.
        web.add_environment(
            "LEDGERAX_STAGING_POWER_URL", f"{public_url}{EDGE_PREFIX}" if public_url else link
        )
        if env_cfg.idle_minutes:
            web.add_environment("LEDGERAX_ACTIVITY_SIGNAL", "true")
        self._daily_jobs(
            cluster, image, web_env, web_secrets, log_group, data, task_subnets, hosts, site_url
        )
        CfnOutput(
            self,
            "AppUrl",
            value=site_url,
            description="Staging address (shows Wake staging while asleep)",
        )
        CfnOutput(self, "ImageTag", value=image_tag)

    def _customer_email(
        self, env_cfg: EnvConfig, task: ecs.FargateTaskDefinition, env: dict[str, str]
    ) -> None:
        """Let the app e-mail invoices, quotes and reminders with Amazon SES.

        Args:
            env_cfg: Environment settings, with a sending domain.
            task: The task that sends.
            env: Container environment to extend.
        """
        names = [str(env_cfg.sending_domain)]
        if env_cfg.mail_redirect_to:
            env["LEDGERAX_EMAIL_REDIRECT_TO"] = env_cfg.mail_redirect_to
            # While SES is in its sandbox it also checks the right to the recipient.
            names.append(env_cfg.mail_redirect_to)
        config_set = configuration_set(env_cfg)
        env["LEDGERAX_CUSTOMER_EMAIL_BACKEND"] = "ledgerax.core.ses.SesEmailBackend"
        env["LEDGERAX_CUSTOMER_EMAIL_FROM"] = f"mail@{env_cfg.sending_domain}"
        env["LEDGERAX_SES_REGION"] = env_cfg.region
        env["LEDGERAX_SES_CONFIGURATION_SET"] = config_set
        arns = [
            self.format_arn(service="ses", resource="identity", resource_name=name)
            for name in names
        ]
        arns.append(
            self.format_arn(service="ses", resource="configuration-set", resource_name=config_set)
        )
        task.task_role.add_to_principal_policy(
            iam.PolicyStatement(actions=["ses:SendEmail", "ses:SendRawEmail"], resources=arns)
        )

    def _cloudfront_prefix_list(self) -> str:
        """Look up the id of CloudFront's origin-facing prefix list at deploy time.

        Looked up by a custom resource rather than at synth time, so ``cdk
        synth`` needs no AWS credentials (CI).

        Returns:
            The prefix list id (a token).
        """
        lookup = cr.AwsCustomResource(
            self,
            "CloudFrontPrefixList",
            on_update=cr.AwsSdkCall(
                service="EC2",
                action="describeManagedPrefixLists",
                parameters={
                    "Filters": [{"Name": "prefix-list-name", "Values": [CLOUDFRONT_PREFIX_LIST]}]
                },
                physical_resource_id=cr.PhysicalResourceId.of(CLOUDFRONT_PREFIX_LIST),
                output_paths=["PrefixLists.0.PrefixListId"],
            ),
            policy=cr.AwsCustomResourcePolicy.from_sdk_calls(
                resources=cr.AwsCustomResourcePolicy.ANY_RESOURCE
            ),
            install_latest_aws_sdk=False,
        )
        return lookup.get_response_field("PrefixLists.0.PrefixListId")

    def _staging_edge(
        self,
        env_cfg: EnvConfig,
        url: lambda_.FunctionUrl,
        kvs: cloudfront.KeyValueStore,
    ) -> cloudfront.Distribution:
        """STAGING ONLY: serve the staging domain over HTTPS with CloudFront.

        The default origin is the app (HTTP, port 8000); a CloudFront Function
        sets its domain name to the running task that the power function put
        in the KeyValueStore, or sends people to the Wake page
        (``/_staging/…``, the staging link) when there is none. Nothing is
        cached. If the task cannot be reached (it just stopped), the Wake page
        is shown. See ``docs/operations/staging-domain.md``.

        Args:
            env_cfg: Environment settings (staging, with domain and certificate).
            url: The staging link (function URL).
            kvs: The KeyValueStore with the task's host name.

        Returns:
            The distribution.
        """
        code = (
            (POWER_CODE / "edge_router.js")
            .read_text()
            .replace("__KVS_ID__", kvs.key_value_store_id)
        )
        router = cloudfront.Function(
            self,
            "EdgeRouter",
            comment="Ledgerax staging: route to the running web task",
            code=cloudfront.FunctionCode.from_inline(code),
            runtime=cloudfront.FunctionRuntime.JS_2_0,
            key_value_store=kvs,
        )
        no_cache = cloudfront.CachePolicy.CACHING_DISABLED
        wake_page = origins.FunctionUrlOrigin(url, custom_headers={"X-Ledgerax-Edge": "1"})
        # The app's origin. Its domain name is replaced on every request by the
        # router (the running task); the function URL host is only a placeholder.
        # Everything else is fixed here: CloudFront rejects changing the port or
        # protocol from a function (FunctionValidationError).
        app = origins.HttpOrigin(
            Fn.select(2, Fn.split("/", url.url)),
            protocol_policy=cloudfront.OriginProtocolPolicy.HTTP_ONLY,
            http_port=APP_PORT,
            connection_attempts=1,
            connection_timeout=Duration.seconds(3),
            read_timeout=Duration.seconds(60),
            # Overwrites any such header from the visitor: the app trusts it for HTTPS.
            custom_headers={"X-Ledgerax-Proto": "https"},
        )
        return cloudfront.Distribution(
            self,
            "Edge",
            comment=f"Ledgerax {env_cfg.name}: {env_cfg.domain}",
            domain_names=[str(env_cfg.domain)],
            certificate=acm.Certificate.from_certificate_arn(
                self, "EdgeCertificate", str(env_cfg.certificate_arn)
            ),
            minimum_protocol_version=cloudfront.SecurityPolicyProtocol.TLS_V1_2_2021,
            http_version=cloudfront.HttpVersion.HTTP2_AND_3,
            # North America and Europe edges only: cheapest, and the users are Dutch.
            price_class=cloudfront.PriceClass.PRICE_CLASS_100,
            default_behavior=cloudfront.BehaviorOptions(
                origin=app,
                viewer_protocol_policy=cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
                allowed_methods=cloudfront.AllowedMethods.ALLOW_ALL,
                cache_policy=no_cache,
                # Includes Host, so the app sees staging.ledgerax.com.
                origin_request_policy=cloudfront.OriginRequestPolicy.ALL_VIEWER,
                function_associations=[
                    cloudfront.FunctionAssociation(
                        function=router, event_type=cloudfront.FunctionEventType.VIEWER_REQUEST
                    )
                ],
            ),
            additional_behaviors={
                # The Wake/Sleep page (function URL; it needs its own Host header).
                f"{EDGE_PREFIX}/*": cloudfront.BehaviorOptions(
                    origin=wake_page,
                    viewer_protocol_policy=cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
                    allowed_methods=cloudfront.AllowedMethods.ALLOW_ALL,
                    cache_policy=no_cache,
                    origin_request_policy=cloudfront.OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,
                )
            },
            # The task went away between two checks: show the Wake page, never cache it.
            error_responses=[
                cloudfront.ErrorResponse(
                    http_status=code,
                    response_http_status=503,
                    response_page_path=f"{EDGE_PREFIX}/status",
                    ttl=Duration.seconds(0),
                )
                for code in (502, 504)
            ],
        )

    def _staging_power(
        self,
        env_cfg: EnvConfig,
        cluster: ecs.Cluster,
        service: ecs.FargateService,
        data: DataStack,
        log_group: logs.LogGroup,
        image_tag: str,
        kvs: cloudfront.KeyValueStore | None = None,
        public_url: str | None = None,
    ) -> lambda_.FunctionUrl:
        """STAGING ONLY: the sleep/wake function, its schedules and the staging link.

        * Optional (``idle_minutes`` > 0): a CloudWatch Logs metric filter
          counts the app's signed-in activity and staging sleeps when idle.
        * Every 5 minutes the function reconciles (e.g. stops the database
          again after RDS restarts it on its own after 7 days).
        * Every night it puts staging to sleep (safety net).
        * Its function URL is the staging link (wake button, then redirect).
        * A custom resource wakes staging (starts the database) before every
          deploy; CloudFormation then sets the task count back.

        Args:
            env_cfg: Environment settings (staging).
            cluster: The ECS cluster.
            service: The web service.
            data: The data stack (database).
            log_group: The app's log group.
            image_tag: Image tag being deployed (re-runs the wake on every deploy).
            kvs: Staging domain only: the KeyValueStore the function keeps the
                running task's host name in (CloudFront routes on it).
            public_url: Staging domain only: ``https://<domain>``; the staging
                link then redirects there instead of to the task.

        Returns:
            The staging link (function URL).
        """
        namespace = f"Ledgerax/{env_cfg.name}"
        if env_cfg.idle_minutes:
            logs.MetricFilter(
                self,
                "ActivityMetric",
                log_group=log_group,
                metric_namespace=namespace,
                metric_name="UserActivity",
                filter_pattern=logs.FilterPattern.literal(f'"{ACTIVITY_MARKER}"'),
                metric_value="1",
            )
        state_param = f"/ledgerax/{env_cfg.name}/power"
        param_arn = f"arn:aws:ssm:{self.region}:{self.account}:parameter{state_param}"
        db_id = data.database.instance_identifier
        # Last route written to the KeyValueStore, whose API calls are billed (SSM is free).
        route_param = f"{state_param}-route"
        common_env = {"STATE_PARAM": state_param, "DB_INSTANCE": db_id}
        db_policy = iam.PolicyStatement(
            actions=["rds:DescribeDBInstances", "rds:StartDBInstance", "rds:StopDBInstance"],
            resources=[data.database.instance_arn],
        )
        param_policy = iam.PolicyStatement(
            actions=["ssm:GetParameter", "ssm:PutParameter"], resources=[param_arn]
        )
        code = _power_code(bundled=kvs is not None)
        edge_env = (
            {
                "KVS_ARN": kvs.key_value_store_arn,
                "PUBLIC_URL": public_url or "",
                "ROUTE_PARAM": route_param,
            }
            if kvs is not None
            else {}
        )

        fn = lambda_.Function(
            self,
            "PowerFunction",
            description=f"Ledgerax {env_cfg.name}: sleep when idle, wake on request",
            runtime=lambda_.Runtime.PYTHON_3_13,
            handler="handler.handler",
            code=code,
            timeout=Duration.seconds(30),
            memory_size=256,
            log_group=logs.LogGroup(
                self,
                "PowerLogs",
                retention=logs.RetentionDays.ONE_MONTH,
                removal_policy=RemovalPolicy.DESTROY,
            ),
            environment={
                **common_env,
                "CLUSTER": cluster.cluster_name,
                "DESIRED_COUNT": str(env_cfg.desired_count),
                "APP_PORT": str(APP_PORT),
                "IDLE_MINUTES": str(env_cfg.idle_minutes),
                "ACTIVITY_NAMESPACE": namespace,
                "ACTIVITY_METRIC": "UserActivity",
                **edge_env,
            },
        )
        fn.add_to_role_policy(db_policy)
        fn.add_to_role_policy(param_policy)
        fn.add_to_role_policy(
            iam.PolicyStatement(
                actions=["ecs:DescribeServices", "ecs:UpdateService"],
                # By cluster, not service ARN: the service's task definition
                # holds this function's URL, so referencing the service here
                # would be a dependency cycle. The cluster has one service.
                resources=[
                    f"arn:aws:ecs:{self.region}:{self.account}:service/{cluster.cluster_name}/*"
                ],
            )
        )
        fn.add_to_role_policy(
            iam.PolicyStatement(
                # These calls do not support resource-level permissions.
                actions=[
                    "ecs:ListServices",
                    "ecs:ListTasks",
                    "ecs:DescribeTasks",
                    "ec2:DescribeNetworkInterfaces",
                    "cloudwatch:GetMetricStatistics",
                ],
                resources=["*"],
            )
        )
        url = fn.add_function_url(auth_type=lambda_.FunctionUrlAuthType.NONE)
        if kvs is not None:
            fn.add_to_role_policy(
                iam.PolicyStatement(
                    actions=[
                        "cloudfront-keyvaluestore:DescribeKeyValueStore",
                        "cloudfront-keyvaluestore:GetKey",
                        "cloudfront-keyvaluestore:PutKey",
                        "cloudfront-keyvaluestore:DeleteKey",
                    ],
                    resources=[kvs.key_value_store_arn],
                )
            )
            fn.add_to_role_policy(
                iam.PolicyStatement(
                    actions=["ssm:GetParameter", "ssm:PutParameter"],
                    resources=[f"{param_arn}-route"],
                )
            )
            # Re-route quickly when a task starts, becomes healthy or stops.
            events.Rule(
                self,
                "PowerOnTaskChange",
                description="Ledgerax staging: point the domain at the running task",
                event_pattern=events.EventPattern(
                    source=["aws.ecs"],
                    detail_type=["ECS Task State Change"],
                    detail={"clusterArn": [cluster.cluster_arn]},
                ),
                targets=[
                    targets.LambdaFunction(
                        fn, event=events.RuleTargetInput.from_object({"action": "check"})
                    )
                ],
            )

        events.Rule(
            self,
            "PowerCheck",
            description="Ledgerax staging: keep the wanted sleep/wake state",
            schedule=events.Schedule.rate(Duration.minutes(5)),
            targets=[
                targets.LambdaFunction(
                    fn, event=events.RuleTargetInput.from_object({"action": "check"})
                )
            ],
        )
        events.Rule(
            self,
            "PowerNightly",
            description="Ledgerax staging: nightly sleep (safety net)",
            schedule=events.Schedule.cron(minute="0", hour=str(env_cfg.nightly_sleep_hour_utc)),
            targets=[
                targets.LambdaFunction(
                    fn,
                    event=events.RuleTargetInput.from_object({"action": "sleep", "by": "nightly"}),
                )
            ],
        )

        def deploy_fn(name: str, handler: str) -> lambda_.Function:
            """Create one of the custom resource's functions.

            Args:
                name: Construct id.
                handler: ``module.function`` in the power code.

            Returns:
                The function.
            """
            f = lambda_.Function(
                self,
                name,
                runtime=lambda_.Runtime.PYTHON_3_13,
                handler=handler,
                code=code,
                timeout=Duration.seconds(30),
                environment=common_env,
            )
            f.add_to_role_policy(db_policy)
            f.add_to_role_policy(param_policy)
            return f

        provider = cr.Provider(
            self,
            "WakeProvider",
            on_event_handler=deploy_fn("WakeOnEvent", "handler.on_event"),
            is_complete_handler=deploy_fn("WakeIsComplete", "handler.is_complete"),
            query_interval=Duration.seconds(20),
            total_timeout=Duration.minutes(30),
        )
        wake = CustomResource(
            self,
            "WakeBeforeDeploy",
            service_token=provider.service_token,
            properties={"ImageTag": image_tag},
        )
        # The database must be up before new tasks run their migrations.
        service.node.add_dependency(wake)
        return url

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
        """Run ``run_daily_jobs`` every day at 06:00 UTC on Fargate.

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
            command=["python", "manage.py", "run_daily_jobs"],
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

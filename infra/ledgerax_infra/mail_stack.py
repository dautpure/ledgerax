"""E-mail in and out with Amazon SES.

Receiving, for the receipt inbox: SES, S3, a queue and a small function.

One hidden address per environment, ``receipts+<label>@<inbound_domain>``.
Nobody logs in to it. See ``docs/operations/inbound-email.md``.

Sending, for invoices, quotes and reminders: a domain to send from, and reports
about every e-mail that reach the app the same way. See
``docs/operations/outbound-email.md``.
"""

from __future__ import annotations

from pathlib import Path

from aws_cdk import CfnOutput, Duration, RemovalPolicy, Stack
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_lambda_event_sources as sources
from aws_cdk import aws_logs as logs
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_secretsmanager as sm
from aws_cdk import aws_ses as ses
from aws_cdk import aws_ses_actions as actions
from aws_cdk import aws_sns as sns
from aws_cdk import aws_sns_subscriptions as subscriptions
from aws_cdk import aws_sqs as sqs
from aws_cdk import custom_resources as cr
from constructs import Construct

from ledgerax_infra.config import EnvConfig

RECEIVER_CODE = Path(__file__).parent / "mail_receiver"
RULE_SET = "ledgerax-inbound"
#: Raw mails are deleted after this; the receipts are in the documents vault by then.
KEEP_RAW_DAYS = 30
#: Wait between two attempts while the app doesn't answer (staging asleep, a deploy).
RETRY_MINUTES = 15
#: Attempts before a mail goes to the dead-letter queue: about 7 days,
#: which leaves 7 of the 14 days SQS keeps a message to look at it.
ATTEMPTS = 672


def configuration_set(env_cfg: EnvConfig) -> str:
    """Name of an environment's SES configuration set.

    Args:
        env_cfg: Environment settings.

    Returns:
        The name, fixed so that the App stack doesn't depend on an output.
    """
    return f"ledgerax-{env_cfg.name}"


class MailRuleSetStack(Stack):
    """The SES receipt rule set, shared by the environments of one AWS account.

    SES has one active rule set per account and region. Staging and production
    each add their own rule to this one, so they never switch each other off.
    """

    def __init__(self, scope: Construct, construct_id: str, **kwargs: object) -> None:
        super().__init__(scope, construct_id, **kwargs)  # type: ignore[arg-type]
        rule_set = ses.CfnReceiptRuleSet(self, "RuleSet", rule_set_name=RULE_SET)
        # CloudFormation can make a rule set but not switch it on.
        activate = cr.AwsCustomResource(
            self,
            "Activate",
            on_update=cr.AwsSdkCall(
                service="SES",
                action="setActiveReceiptRuleSet",
                parameters={"RuleSetName": RULE_SET},
                physical_resource_id=cr.PhysicalResourceId.of(RULE_SET),
            ),
            policy=cr.AwsCustomResourcePolicy.from_statements(
                [iam.PolicyStatement(actions=["ses:SetActiveReceiptRuleSet"], resources=["*"])]
            ),
            install_latest_aws_sdk=False,
        )
        activate.node.add_dependency(rule_set)


class MailStack(Stack):
    """Receives the mail of one environment and hands it to the app.

    SES checks for spam and viruses, stores the raw mail in S3 and announces
    it; a queue keeps it until the app took it, so nothing is lost while the
    app is asleep or being deployed.

    Attributes:
        secret: Shared with the app, which checks each call with it.
    """

    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        *,
        env_cfg: EnvConfig,
        **kwargs: object,
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)  # type: ignore[arg-type]
        domain = str(env_cfg.inbound_domain)
        # Made here, not in the App stack: the App stack of an older version (a
        # rollback) must not have to give up something this stack still uses.
        self.secret = sm.Secret(
            self,
            "InboundEmailSecret",
            description="Ledgerax: signs e-mail handed to /inbound/email/",
            generate_secret_string=sm.SecretStringGenerator(
                password_length=64, exclude_punctuation=True
            ),
        )
        identity = ses.EmailIdentity(self, "Domain", identity=ses.Identity.domain(domain))
        bucket = s3.Bucket(
            self,
            "RawMail",
            encryption=s3.BucketEncryption.S3_MANAGED,
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            enforce_ssl=True,
            lifecycle_rules=[s3.LifecycleRule(expiration=Duration.days(KEEP_RAW_DAYS))],
            removal_policy=RemovalPolicy.RETAIN,
        )
        topic = sns.Topic(self, "Received")
        topic.add_to_resource_policy(
            iam.PolicyStatement(
                actions=["sns:Publish"],
                principals=[iam.ServicePrincipal("ses.amazonaws.com")],
                resources=[topic.topic_arn],
                conditions={"StringEquals": {"AWS:SourceAccount": self.account}},
            )
        )
        failed = sqs.Queue(self, "Failed", retention_period=Duration.days(14), enforce_ssl=True)
        queue = sqs.Queue(
            self,
            "Waiting",
            visibility_timeout=Duration.minutes(RETRY_MINUTES),
            retention_period=Duration.days(14),
            enforce_ssl=True,
            dead_letter_queue=sqs.DeadLetterQueue(queue=failed, max_receive_count=ATTEMPTS),
        )
        topic.add_subscription(subscriptions.SqsSubscription(queue, raw_message_delivery=True))

        receiver = lambda_.Function(
            self,
            "Receiver",
            runtime=lambda_.Runtime.PYTHON_3_13,
            handler="receiver.handler",
            code=lambda_.Code.from_asset(str(RECEIVER_CODE), exclude=["__pycache__"]),
            timeout=Duration.seconds(110),
            memory_size=512,
            environment={
                "INBOUND_URL": f"https://{env_cfg.domain}/inbound/email/",
                "SECRET_ARN": self.secret.secret_arn,
            },
            log_group=logs.LogGroup(
                self,
                "ReceiverLogs",
                retention=logs.RetentionDays.THREE_MONTHS,
                removal_policy=RemovalPolicy.DESTROY,
            ),
        )
        receiver.add_event_source(
            # Two at a time at most: a mail can be 40 MB and the app is small.
            sources.SqsEventSource(queue, batch_size=1, max_concurrency=2)
        )
        bucket.grant_read(receiver)
        self.secret.grant_read(receiver)

        rule = ses.ReceiptRule(
            self,
            "Rule",
            rule_set=ses.ReceiptRuleSet.from_receipt_rule_set_name(self, "RuleSet", RULE_SET),
            recipients=[domain],
            scan_enabled=True,
            actions=[actions.S3(bucket=bucket, object_key_prefix="mail/", topic=topic)],
        )
        # SES tries the topic when the rule is made.
        rule.node.add_dependency(topic)

        CfnOutput(self, "InboundDomain", value=domain)
        CfnOutput(
            self,
            "MxRecord",
            value=f"10 inbound-smtp.{env_cfg.region}.amazonaws.com",
            description=f"MX record for {domain} (Cloudflare)",
        )
        for number, record in enumerate(identity.dkim_records, start=1):
            CfnOutput(
                self,
                f"DkimName{number}",
                value=record.name,
                description=f"CNAME record {number}: name (Cloudflare, DNS only)",
            )
            CfnOutput(
                self,
                f"DkimTarget{number}",
                value=record.value,
                description=f"CNAME record {number}: target",
            )
        CfnOutput(self, "FailedMailQueue", value=failed.queue_name)
        if env_cfg.sending_domain:
            self._sending(env_cfg)

    def _sending(self, env_cfg: EnvConfig) -> None:
        """Let the app send e-mail and hear what happened to it.

        Args:
            env_cfg: Environment settings, with a sending domain.
        """
        domain = str(env_cfg.sending_domain)
        if domain != env_cfg.inbound_domain:  # else it is verified for receiving already
            sender = ses.EmailIdentity(self, "SendingDomain", identity=ses.Identity.domain(domain))
            for number, record in enumerate(sender.dkim_records, start=1):
                CfnOutput(
                    self,
                    f"SendingDkimName{number}",
                    value=record.name,
                    description=f"Sending, CNAME record {number}: name (Cloudflare, DNS only)",
                )
                CfnOutput(
                    self,
                    f"SendingDkimTarget{number}",
                    value=record.value,
                    description=f"Sending, CNAME record {number}: target",
                )
        reports = sns.Topic(self, "Reports")
        allow = reports.add_to_resource_policy(
            iam.PolicyStatement(
                actions=["sns:Publish"],
                principals=[iam.ServicePrincipal("ses.amazonaws.com")],
                resources=[reports.topic_arn],
                conditions={"StringEquals": {"AWS:SourceAccount": self.account}},
            )
        )
        failed = sqs.Queue(
            self, "ReportsFailed", retention_period=Duration.days(14), enforce_ssl=True
        )
        queue = sqs.Queue(
            self,
            "ReportsWaiting",
            visibility_timeout=Duration.minutes(RETRY_MINUTES),
            retention_period=Duration.days(14),
            enforce_ssl=True,
            dead_letter_queue=sqs.DeadLetterQueue(queue=failed, max_receive_count=ATTEMPTS),
        )
        reports.add_subscription(subscriptions.SqsSubscription(queue, raw_message_delivery=True))
        forwarder = lambda_.Function(
            self,
            "ReportForwarder",
            runtime=lambda_.Runtime.PYTHON_3_13,
            handler="receiver.events_handler",
            code=lambda_.Code.from_asset(str(RECEIVER_CODE), exclude=["__pycache__"]),
            timeout=Duration.seconds(110),
            memory_size=128,
            environment={
                "EVENTS_URL": f"https://{env_cfg.domain}/outbound/events/",
                "SECRET_ARN": self.secret.secret_arn,
            },
            log_group=logs.LogGroup(
                self,
                "ReportForwarderLogs",
                retention=logs.RetentionDays.THREE_MONTHS,
                removal_policy=RemovalPolicy.DESTROY,
            ),
        )
        forwarder.add_event_source(sources.SqsEventSource(queue, batch_size=1, max_concurrency=2))
        self.secret.grant_read(forwarder)
        # The app names this set in every e-mail it sends.
        config_set = ses.CfnConfigurationSet(
            self,
            "Sending",
            name=configuration_set(env_cfg),
            suppression_options=ses.CfnConfigurationSet.SuppressionOptionsProperty(
                suppressed_reasons=["BOUNCE", "COMPLAINT"]
            ),
        )
        destination = ses.CfnConfigurationSetEventDestination(
            self,
            "SendingReports",
            configuration_set_name=config_set.ref,
            event_destination=ses.CfnConfigurationSetEventDestination.EventDestinationProperty(
                name="app",
                enabled=True,
                matching_event_types=["delivery", "bounce", "complaint", "reject", "deliveryDelay"],
                sns_destination=ses.CfnConfigurationSetEventDestination.SnsDestinationProperty(
                    topic_arn=reports.topic_arn
                ),
            ),
        )
        if allow.policy_dependable is not None:
            destination.node.add_dependency(allow.policy_dependable)
        CfnOutput(self, "FailedReportsQueue", value=failed.queue_name)

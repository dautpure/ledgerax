"""Typed view of the ``ledgerax`` block in ``cdk.json``.

The account ids in cdk.json must be the real staging and production accounts
with the real staging and production AWS account ids before the first deploy.
The same id may be used for both while there is only one account.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

#: Bedrock models the app may use to read receipts, without region prefix; the
#: app calls their EU profiles (``eu.`` + this). The platform admin picks one per
#: account. Keep equal to ``ledgerax/receipts/ai_models.py`` (a test checks it).
RECEIPT_AI_MODELS = (
    "anthropic.claude-haiku-4-5-20251001-v1:0",
    "anthropic.claude-haiku-5-5",
    "anthropic.claude-sonnet-5-5",
)


@dataclass(frozen=True)
class EnvConfig:
    """Settings for one deployment environment.

    Attributes:
        name: ``staging`` or ``prod``.
        account: AWS account id the environment lives in.
        region: AWS region.
        domain: Public host name (e.g. ``app.ledgerax.nl``), or None to use
            the load balancer's DNS name over HTTP.
        certificate_arn: ACM certificate for ``domain``: in the same region
            for a load balancer, in ``us-east-1`` for staging without one
            (CloudFront only takes certificates from there). Without it the
            domain is not used yet.
        auth_mode: ``cognito`` (needs domain + certificate) or ``local``.
        multi_az: Run RDS in two availability zones.
        nat_gateways: NAT gateways for outbound traffic (1 saves cost; 0 only
            together with ``tasks_in_public_subnets``, staging only).
        db_instance: RDS instance type, e.g. ``t4g.micro``.
        desired_count: Number of web tasks.
        cpu: Fargate CPU units per task.
        memory: Fargate memory (MiB) per task.
        object_lock_mode: S3 Object Lock mode for documents: ``GOVERNANCE``
            (admins can override; staging) or ``COMPLIANCE`` (nobody can; prod).
        demo_tools: Whether demo-data tools are enabled (never in prod).
        tasks_in_public_subnets: STAGING ONLY, NEVER FOR PRODUCTION. Run the
            Fargate tasks in the public subnets with a public IP so staging
            needs no NAT gateway (about $35 a month saved). The tasks still
            accept traffic only from the load balancer and the database stays
            in the isolated subnets, but production keeps its tasks in private
            subnets behind NAT. ``load`` refuses this setting for ``prod``.
        load_balancer: Put an Application Load Balancer in front of the web
            tasks. STAGING may set it to false (saves about $27 a month): each
            task then serves the app on its own public address and the staging
            link sends people there. ``load`` refuses false for ``prod``.
        sleep_when_idle: STAGING ONLY, NEVER FOR PRODUCTION. Sleep (stop the
            web tasks and the database) when someone presses Sleep, every night
            at ``nightly_sleep_hour_utc`` and, if ``idle_minutes`` is set, after
            that long without signed-in activity; the staging link's Wake
            button starts them again. Needs ``load_balancer`` false and
            ``tasks_in_public_subnets``. See ``docs/operations/staging-sleep.md``.
        idle_minutes: Minutes without signed-in activity before staging sleeps;
            0 turns automatic idle sleep off (Sleep button and nightly only).
        nightly_sleep_hour_utc: Hour (UTC) of the nightly safety-net sleep.
        inbound_domain: Domain that receives receipts by e-mail, e.g.
            ``in.ledgerax.com``, or None for no mail receiver. Each environment
            needs its own. Needs a domain with a certificate. See
            ``docs/operations/inbound-email.md``.
        sending_domain: Domain that invoices, quotes and reminders are sent
            from (``mail@<domain>``), or None to keep sending off. May be the
            inbound domain. Needs ``inbound_domain``, whose signing secret also
            protects the delivery reports. See
            ``docs/operations/outbound-email.md``.
        mail_redirect_to: Send every e-mail to this address instead of to the
            customer. For staging; ``load`` refuses it for ``prod``.
    """

    name: str
    account: str
    region: str
    domain: str | None
    certificate_arn: str | None
    auth_mode: str
    multi_az: bool
    nat_gateways: int
    db_instance: str
    desired_count: int
    cpu: int
    memory: int
    object_lock_mode: str
    demo_tools: bool
    tasks_in_public_subnets: bool = False
    load_balancer: bool = True
    sleep_when_idle: bool = False
    idle_minutes: int = 120
    nightly_sleep_hour_utc: int = 1
    inbound_domain: str | None = None
    sending_domain: str | None = None
    mail_redirect_to: str | None = None

    @property
    def https(self) -> bool:
        """True when a domain and certificate are configured."""
        return bool(self.domain and self.certificate_arn)

    @property
    def edge(self) -> bool:
        """True when CloudFront serves the domain (staging without a load balancer).

        See ``docs/operations/staging-domain.md``.
        """
        return self.https and not self.load_balancer


@dataclass(frozen=True)
class LedgeraxConfig:
    """Top-level infrastructure settings.

    Attributes:
        github_repo: ``owner/name`` allowed to deploy through OIDC.
        github_owner_id: Numeric GitHub id of the owner.
        github_repo_id: Numeric GitHub id of the repository. Repositories
            created after 15 July 2026 get OIDC subjects in the immutable form
            ``repo:owner@OWNER_ID/name@REPO_ID:...``, so the trust policy
            needs both ids.
        region: Default AWS region.
        ecr_account: Account holding the shared ECR repository (images are
            built once and promoted from staging to prod unchanged).
        environments: Per-environment settings by name.
    """

    github_repo: str
    github_owner_id: str
    github_repo_id: str
    region: str
    ecr_account: str
    environments: dict[str, EnvConfig]


def load(raw: dict[str, Any]) -> LedgeraxConfig:
    """Parse the ``ledgerax`` context block.

    Args:
        raw: The dict from ``cdk.json``.

    Returns:
        The parsed configuration.

    Raises:
        ValueError: If prod enables demo tools, public-subnet tasks, sleeping or
            drops its load balancer; or an environment has no NAT gateway while
            its tasks are in private subnets; or sleeping is set up without its
            prerequisites; or a CloudFront certificate is not in ``us-east-1``;
            or mail is received without HTTPS or on another environment's domain;
            or mail is sent without a receiver for its reports; or staging would
            mail real customers, or prod would not.
    """
    envs: dict[str, EnvConfig] = {}
    for name, e in raw["environments"].items():
        e = {
            "domain": None,
            "certificate_arn": None,
            "inbound_domain": None,
            "sending_domain": None,
            "mail_redirect_to": None,
            **e,
        }  # CDK drops null context values
        cfg = EnvConfig(
            name=name,
            region=e.get("region", raw["region"]),
            # Keys starting with "_" are notes for humans (JSON has no comments).
            **{k: v for k, v in e.items() if k != "region" and not k.startswith("_")},
        )
        if name == "prod" and cfg.demo_tools:
            raise ValueError("demo_tools must be false in prod")
        if name == "prod" and cfg.tasks_in_public_subnets:
            # Staging-only cost saving. Production keeps private subnets + NAT.
            raise ValueError("tasks_in_public_subnets is for staging only, never prod")
        if name == "prod" and (cfg.sleep_when_idle or not cfg.load_balancer):
            # Staging-only cost saving. Production is always on, behind its load balancer.
            raise ValueError("sleep_when_idle and load_balancer=false are for staging only")
        if cfg.sleep_when_idle and (cfg.load_balancer or not cfg.tasks_in_public_subnets):
            raise ValueError(
                f"{name}: sleep_when_idle needs load_balancer=false and "
                "tasks_in_public_subnets=true"
            )
        if not cfg.load_balancer and not cfg.tasks_in_public_subnets:
            raise ValueError(f"{name}: load_balancer=false needs tasks_in_public_subnets=true")
        if cfg.nat_gateways == 0 and not cfg.tasks_in_public_subnets:
            raise ValueError(
                f"{name}: nat_gateways=0 needs tasks_in_public_subnets=true "
                "(tasks in private subnets cannot reach ECR or Secrets Manager)"
            )
        if cfg.edge and ":us-east-1:" not in str(cfg.certificate_arn):
            raise ValueError(
                f"{name}: without a load balancer the domain is served by CloudFront, "
                "which needs a certificate_arn from us-east-1"
            )
        if cfg.inbound_domain and not cfg.https:
            # Mail is posted to the app, so it must travel over HTTPS.
            raise ValueError(f"{name}: inbound_domain needs domain and certificate_arn")
        if cfg.inbound_domain and cfg.inbound_domain in {o.inbound_domain for o in envs.values()}:
            raise ValueError(f"{name}: inbound_domain is used by another environment")
        if cfg.sending_domain and not cfg.inbound_domain:
            raise ValueError(f"{name}: sending_domain needs inbound_domain")
        if name == "prod" and cfg.mail_redirect_to:
            raise ValueError("mail_redirect_to is for staging only: customers would get nothing")
        if name != "prod" and cfg.sending_domain and not cfg.mail_redirect_to:
            raise ValueError(f"{name}: sending_domain needs mail_redirect_to outside prod")
        if cfg.auth_mode == "cognito" and not cfg.https:
            # Cognito only accepts HTTPS callback URLs.
            cfg = EnvConfig(**{**cfg.__dict__, "auth_mode": "local"})
        envs[name] = cfg
    return LedgeraxConfig(
        github_repo=raw["github_repo"],
        github_owner_id=str(raw["github_owner_id"]),
        github_repo_id=str(raw["github_repo_id"]),
        region=raw["region"],
        ecr_account=raw["ecr_account"],
        environments=envs,
    )

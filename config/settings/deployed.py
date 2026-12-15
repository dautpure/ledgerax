"""Hardening shared by staging and production (behind the AWS ALB)."""

from .base import *

DEBUG = False
#: Header the proxy in front sets when the visitor used HTTPS: X-Forwarded-Proto
#: from the load balancer; on staging with its domain, CloudFront's own header
#: (``HTTP_X_LEDGERAX_PROTO``, see docs/operations/staging-domain.md).
SECURE_PROXY_SSL_HEADER = (
    env("DJANGO_SECURE_PROXY_SSL_HEADER", default="HTTP_X_FORWARDED_PROTO"),
    "https",
)
#: Redirect to HTTPS only once a certificate is attached to the load balancer.
SECURE_SSL_REDIRECT = env.bool("DJANGO_SECURE_SSL_REDIRECT", default=False)
SESSION_COOKIE_SECURE = SECURE_SSL_REDIRECT
CSRF_COOKIE_SECURE = SECURE_SSL_REDIRECT
SECURE_HSTS_SECONDS = 31536000 if SECURE_SSL_REDIRECT else 0
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"

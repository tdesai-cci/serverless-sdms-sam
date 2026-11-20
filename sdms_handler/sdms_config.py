"""Shared configuration helper for SDMS Lambdas.

Instead of baking settings into environment variables (which require a
redeploy to change), the app reads them from SSM Parameter Store at runtime:

    /sdms/<stage>/config/log-level
    /sdms/<stage>/config/app-name
    /sdms/<stage>/email/from-address
    /sdms/<stage>/email/welcome-subject
    /sdms/<stage>/email/welcome-template

Values are cached in memory for CACHE_TTL_SECONDS so we don't call SSM on
every request. A parameter change therefore takes effect within ~60 seconds,
with no redeploy.
"""
import time

import boto3

# One SSM client per container (reused across invocations)
ssm = boto3.client("ssm")

# How long a fetched value stays valid before we re-check Parameter Store
CACHE_TTL_SECONDS = 60

_cache = {}
_cache_expires_at = 0.0


def get_param(name):
    """Return the current value of an SSM parameter (cached for ~60 seconds)."""
    global _cache_expires_at

    now = time.monotonic()

    # Cache expired -> drop everything; each value re-fetches on next use
    if now >= _cache_expires_at:
        _cache.clear()
        _cache_expires_at = now + CACHE_TTL_SECONDS

    if name not in _cache:
        _cache[name] = ssm.get_parameter(Name=name)["Parameter"]["Value"]

    return _cache[name]

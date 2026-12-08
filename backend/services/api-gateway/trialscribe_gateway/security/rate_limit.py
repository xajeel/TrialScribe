"""Redis-backed fixed-window request throttling for the public gateway."""

from __future__ import annotations

import hashlib
import hmac
import os
from dataclasses import dataclass
from typing import Any, Protocol

from trialscribe_gateway.config import GatewaySettings
from trialscribe_gateway.utils.constant import (
    FIXED_WINDOW_SCRIPT,
    RATE_LIMIT_FAMILY_AUTH,
)


class AsyncRateLimitBackend(Protocol):
    async def eval(
        self,
        script: str,
        numkeys: int,
        *keys_and_args: Any,
    ) -> Any: ...


@dataclass(frozen=True, slots=True)
class RateLimitDecision:
    allowed: bool
    retry_after: int | None = None


class GatewayRateLimiter:
    """Share fixed-window request counters across gateway replicas via Redis."""

    def __init__(
        self,
        backend: AsyncRateLimitBackend,
        settings: GatewaySettings,
    ) -> None:
        self._backend = backend
        self._api_limit = settings.gateway_rate_limit_requests
        self._auth_limit = settings.gateway_rate_limit_auth_requests
        self._window_seconds = settings.gateway_rate_limit_window_seconds
        secret = settings.gateway_rate_limit_hmac_secret
        self._hmac_key = secret.encode() if secret is not None else os.urandom(32)

    async def check(self, host: str, family: str) -> RateLimitDecision:
        key = self._key(family, host)
        raw_result = await self._backend.eval(
            FIXED_WINDOW_SCRIPT,
            1,
            key,
            self._window_seconds,
        )
        count, ttl = int(raw_result[0]), int(raw_result[1])
        limit = (
            self._auth_limit if family == RATE_LIMIT_FAMILY_AUTH else self._api_limit
        )
        if count <= limit:
            return RateLimitDecision(allowed=True)
        return RateLimitDecision(allowed=False, retry_after=max(ttl, 1))

    def _key(self, family: str, host: str) -> str:
        message = f"{family}\0{host}".encode()
        digest = hmac.new(self._hmac_key, message, hashlib.sha256).hexdigest()
        return f"trialscribe:gateway:rl:{digest}"

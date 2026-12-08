import base64
import hashlib
import hmac
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from pydantic import ValidationError

import trialscribe_gateway.api.app as app_module
from trialscribe_gateway.config import GatewaySettings
from trialscribe_gateway.security.rate_limit import GatewayRateLimiter
from trialscribe_gateway.utils.constant import (
    RATE_LIMIT_FAMILY_API,
    RATE_LIMIT_FAMILY_AUTH,
    SERVICE_UNAVAILABLE_DETAIL,
    TOO_MANY_REQUESTS_DETAIL,
)

ORIGIN = "http://localhost:5173"
HMAC_SECRET = "test-rate-limit-secret"


class FakeRedis:
    def __init__(self) -> None:
        self.counts: dict[str, int] = {}
        self.ttls: dict[str, int] = {}
        self.calls: list[tuple[str, int, tuple[Any, ...]]] = []

    async def eval(
        self,
        script: str,
        numkeys: int,
        *keys_and_args: Any,
    ) -> list[int]:
        self.calls.append((script, numkeys, keys_and_args))
        key = str(keys_and_args[0])
        window = int(keys_and_args[1])
        self.counts[key] = self.counts.get(key, 0) + 1
        self.ttls.setdefault(key, window)
        return [self.counts[key], self.ttls[key]]

    def expire_window(self) -> None:
        self.counts.clear()
        self.ttls.clear()


class LifecycleClient:
    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs

    async def aclose(self) -> None:
        return None


def install_client_factory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app_module.httpx, "AsyncClient", LifecycleClient)


def install_ok_upstream(monkeypatch: pytest.MonkeyPatch) -> None:
    class Body(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield b"{}"

    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=Body())

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(app_module.httpx, "AsyncClient", lambda **_kwargs: client)


def gateway_settings(**overrides: object) -> GatewaySettings:
    public_key = Ed25519PrivateKey.generate().public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    values: dict[str, object] = {
        "gateway_auth_service_url": "http://auth.internal:8001",
        "gateway_user_service_url": "http://user.internal:8002",
        "gateway_ai_service_url": "http://ai.internal:8003",
        "gateway_worker_service_url": "http://worker.internal:8004",
        "gateway_cors_origins": [ORIGIN],
        "gateway_upstream_connect_timeout_seconds": 2,
        "gateway_upstream_read_timeout_seconds": 60,
        "gateway_upstream_write_timeout_seconds": 60,
        "gateway_upstream_pool_timeout_seconds": 2,
        "auth_jwt_public_key_b64": base64.b64encode(public_key).decode(),
        "auth_jwt_issuer": "trialscribe-auth",
        "auth_jwt_audience": "trialscribe-api",
        "gateway_rate_limit_hmac_secret": HMAC_SECRET,
        "redis_url": "redis://:test-password@localhost:6379/0",
    }
    values.update(overrides)
    return GatewaySettings(**values)


@pytest.mark.anyio
async def test_api_family_denies_the_fourth_request_in_the_window() -> None:
    backend = FakeRedis()
    limiter = GatewayRateLimiter(
        backend,
        gateway_settings(gateway_rate_limit_requests=3),
    )

    allowed = [await limiter.check("127.0.0.1", RATE_LIMIT_FAMILY_API) for _ in range(3)]
    denied = await limiter.check("127.0.0.1", RATE_LIMIT_FAMILY_API)

    assert all(decision.allowed for decision in allowed)
    assert denied.allowed is False
    assert denied.retry_after == 60
    assert len(backend.calls) == 4


@pytest.mark.anyio
async def test_window_expiry_resets_counter_and_shared_backend_across_instances() -> None:
    backend = FakeRedis()
    settings = gateway_settings(gateway_rate_limit_requests=2)
    gateway_one = GatewayRateLimiter(backend, settings)
    gateway_two = GatewayRateLimiter(backend, settings)

    assert (await gateway_one.check("127.0.0.1", RATE_LIMIT_FAMILY_API)).allowed is True
    assert (await gateway_two.check("127.0.0.1", RATE_LIMIT_FAMILY_API)).allowed is True
    assert (await gateway_one.check("127.0.0.1", RATE_LIMIT_FAMILY_API)).allowed is False

    backend.expire_window()
    assert (await gateway_two.check("127.0.0.1", RATE_LIMIT_FAMILY_API)).allowed is True


@pytest.mark.anyio
async def test_auth_family_uses_its_own_limit() -> None:
    limiter = GatewayRateLimiter(
        FakeRedis(),
        gateway_settings(
            gateway_rate_limit_requests=3,
            gateway_rate_limit_auth_requests=1,
        ),
    )

    assert (await limiter.check("127.0.0.1", RATE_LIMIT_FAMILY_AUTH)).allowed is True
    assert (await limiter.check("127.0.0.1", RATE_LIMIT_FAMILY_AUTH)).allowed is False
    assert (await limiter.check("127.0.0.1", RATE_LIMIT_FAMILY_API)).allowed is True


def test_health_metrics_and_options_are_not_rate_limited(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_client_factory(monkeypatch)
    application = app_module.create_app(
        gateway_settings(gateway_rate_limit_requests=1),
    )

    with TestClient(application) as client:
        statuses = [
            client.get("/health/live").status_code,
            client.get("/health/live").status_code,
            client.get("/health/ready").status_code,
            client.get("/metrics").status_code,
            client.options(
                "/v1/auth/login",
                headers={
                    "Origin": ORIGIN,
                    "Access-Control-Request-Method": "POST",
                },
            ).status_code,
        ]

    assert statuses == [200, 200, 200, 200, 200]


def test_auth_login_returns_safe_429_without_hmac_digest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_ok_upstream(monkeypatch)
    application = app_module.create_app(
        gateway_settings(gateway_rate_limit_auth_requests=1),
    )
    digest = hmac.new(
        HMAC_SECRET.encode(),
        f"{RATE_LIMIT_FAMILY_AUTH}\0testclient".encode(),
        hashlib.sha256,
    ).hexdigest()

    with TestClient(application) as client:
        client.post("/v1/auth/login")
        limited = client.post("/v1/auth/login")

    assert limited.status_code == 429
    assert limited.json() == {"detail": TOO_MANY_REQUESTS_DETAIL}
    assert limited.headers["retry-after"].isdigit()
    assert digest not in limited.text
    assert "trialscribe:gateway:rl:" not in limited.text


def test_redis_failure_fails_closed_with_safe_503(
    monkeypatch: pytest.MonkeyPatch,
    fake_gateway_redis: Any,
) -> None:
    install_ok_upstream(monkeypatch)
    fake_gateway_redis.fail = True
    application = app_module.create_app(gateway_settings())

    with TestClient(application) as client:
        response = client.post("/v1/auth/login")

    assert response.status_code == 503
    assert response.json() == {"detail": SERVICE_UNAVAILABLE_DETAIL}
    assert "secret" not in response.text


def test_zero_rate_limit_is_rejected() -> None:
    with pytest.raises(ValidationError):
        gateway_settings(gateway_rate_limit_requests=0)

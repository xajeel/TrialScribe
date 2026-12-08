from __future__ import annotations

from typing import Any

import pytest

import trialscribe_gateway.api.app as app_module


class FakeRedis:
    """Minimal async Redis test double supporting fixed-window Lua eval."""

    def __init__(self) -> None:
        self.counts: dict[str, int] = {}
        self.ttls: dict[str, int] = {}
        self.calls: list[tuple[str, int, tuple[Any, ...]]] = []
        self.fail = False
        self.ready = True
        self.closed = False

    async def eval(
        self,
        script: str,
        numkeys: int,
        *keys_and_args: Any,
    ) -> list[int]:
        if self.fail:
            raise ConnectionError("redis://:secret@internal:6379/0")
        self.calls.append((script, numkeys, keys_and_args))
        key = str(keys_and_args[0])
        window = int(keys_and_args[1])
        self.counts[key] = self.counts.get(key, 0) + 1
        self.ttls.setdefault(key, window)
        return [self.counts[key], self.ttls[key]]

    async def ping(self) -> bool:
        if self.fail:
            raise ConnectionError("redis://:secret@internal:6379/0")
        return self.ready

    async def aclose(self) -> None:
        self.closed = True

    def expire_window(self) -> None:
        self.counts.clear()
        self.ttls.clear()


@pytest.fixture(autouse=True)
def fake_gateway_redis(monkeypatch: pytest.MonkeyPatch) -> FakeRedis:
    redis = FakeRedis()
    monkeypatch.setattr(app_module.Redis, "from_url", lambda _url: redis)
    return redis

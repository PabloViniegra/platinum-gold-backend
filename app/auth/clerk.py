import hashlib
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack
from typing import cast

from clerk_backend_api import Clerk
from clerk_backend_api.models.clerkbaseerror import ClerkBaseError
from clerk_backend_api.utils.retries import BackoffStrategy, RetryConfig

from app.auth.principal import (
    ApiPrincipal,
    AuthUnavailableError,
    InvalidApiKeyError,
)

_INVALID_STATUSES = frozenset({400, 404})
_NO_RETRIES = RetryConfig("none", BackoffStrategy(0, 0, 0, 0), False)
DEFAULT_VERIFY_CACHE_TTL_SECONDS = 30.0
DEFAULT_VERIFY_CACHE_MAX_SIZE = 1024

VerifyApiKey = Callable[..., Awaitable[object]]


class UnavailableApiKeyVerifier:
    async def verify(self, secret: str) -> ApiPrincipal:
        raise AuthUnavailableError


class ClerkApiKeyVerifier:
    def __init__(
        self,
        verify_api_key: VerifyApiKey,
        timeout_ms: int,
        *,
        cache_ttl_seconds: float = DEFAULT_VERIFY_CACHE_TTL_SECONDS,
        cache_max_size: int = DEFAULT_VERIFY_CACHE_MAX_SIZE,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self._verify_api_key = verify_api_key
        self._timeout_ms = timeout_ms
        self._cache_ttl_seconds = cache_ttl_seconds
        self._cache_max_size = cache_max_size
        self._clock = clock
        self._wall_clock = wall_clock
        self._cache: OrderedDict[str, tuple[ApiPrincipal, float]] = OrderedDict()

    async def verify(self, secret: str) -> ApiPrincipal:
        cache_key = (
            hashlib.sha256(secret.encode()).hexdigest()
            if self._cache_ttl_seconds > 0 and self._cache_max_size > 0
            else None
        )
        if cache_key is not None:
            cached = self._cache.get(cache_key)
            if cached is not None:
                principal, expires_at = cached
                if self._clock() < expires_at:
                    self._cache.move_to_end(cache_key)
                    return principal
                del self._cache[cache_key]

        try:
            result = await self._verify_api_key(
                secret=secret,
                timeout_ms=self._timeout_ms,
                retries=_NO_RETRIES,
            )
        except ClerkBaseError as exc:
            if exc.status_code in _INVALID_STATUSES:
                raise InvalidApiKeyError from None
            raise AuthUnavailableError from None
        except Exception:
            raise AuthUnavailableError from None

        if getattr(result, "expired", False) or getattr(result, "revoked", False):
            raise InvalidApiKeyError

        subject = getattr(result, "subject", None)
        if not isinstance(subject, str) or not subject:
            raise InvalidApiKeyError

        scopes: list[str] = []
        raw_scopes = getattr(result, "scopes", None)
        if isinstance(raw_scopes, list):
            for item in cast(list[object], raw_scopes):
                if isinstance(item, str):
                    scopes.append(item)
        principal = ApiPrincipal(user_id=subject, scopes=frozenset(scopes))

        if cache_key is not None:
            effective_ttl = self._cache_ttl_seconds
            expiration_ms = getattr(result, "expiration", None)
            if isinstance(expiration_ms, (int, float)) and not isinstance(
                expiration_ms, bool
            ):
                remaining_seconds = (expiration_ms / 1000.0) - self._wall_clock()
                effective_ttl = min(effective_ttl, remaining_seconds)
            if effective_ttl > 0:
                self._cache[cache_key] = (
                    principal,
                    self._clock() + effective_ttl,
                )
                self._cache.move_to_end(cache_key)
                while len(self._cache) > self._cache_max_size:
                    self._cache.popitem(last=False)

        return principal


async def bind_api_key_verifier(
    stack: AsyncExitStack,
    secret: str | None,
    timeout_ms: int,
) -> UnavailableApiKeyVerifier | ClerkApiKeyVerifier:
    if not secret:
        return UnavailableApiKeyVerifier()
    client = await stack.enter_async_context(
        cast(
            AbstractAsyncContextManager[Clerk],
            Clerk(bearer_auth=secret, timeout_ms=timeout_ms),
        )
    )
    return ClerkApiKeyVerifier(
        client.api_keys.verify_api_key_async,
        timeout_ms,
    )

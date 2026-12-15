from types import SimpleNamespace

import httpx
import pytest
from clerk_backend_api.models.clerkbaseerror import ClerkBaseError

from app.auth.clerk import ClerkApiKeyVerifier, UnavailableApiKeyVerifier
from app.auth.principal import AuthUnavailableError, InvalidApiKeyError


class FakeApiKeys:
    def __init__(
        self,
        result: object | None = None,
        error: Exception | None = None,
    ) -> None:
        self.result = result
        self.error = error
        self.calls = 0

    async def verify_api_key_async(
        self,
        *,
        secret: str,
        timeout_ms: int | None = None,
        retries: object = None,
    ) -> object:
        self.calls += 1
        if self.error is not None:
            raise self.error
        assert self.result is not None
        return self.result


def clerk_error(status_code: int) -> ClerkBaseError:
    request = httpx.Request("POST", "https://api.clerk.com/v1/api_keys/verify")
    return ClerkBaseError("clerk error", httpx.Response(status_code, request=request))


def verify_result(
    *,
    subject: str = "user_1",
    scopes: list[str] | None = None,
    expired: bool = False,
    revoked: bool = False,
    expiration: float | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        subject=subject,
        scopes=scopes or ["api:access"],
        expired=expired,
        revoked=revoked,
        expiration=expiration,
    )


@pytest.mark.asyncio
async def test_maps_subject_and_scopes_to_principal() -> None:
    verifier = ClerkApiKeyVerifier(
        FakeApiKeys(
            result=verify_result(scopes=["api:access", "items:read"])
        ).verify_api_key_async,
        timeout_ms=2000,
    )

    principal = await verifier.verify("ak_valid")

    assert principal.user_id == "user_1"
    assert principal.scopes == frozenset({"api:access", "items:read"})


@pytest.mark.asyncio
async def test_expired_key_is_invalid() -> None:
    verifier = ClerkApiKeyVerifier(
        FakeApiKeys(result=verify_result(expired=True)).verify_api_key_async,
        timeout_ms=2000,
    )

    with pytest.raises(InvalidApiKeyError):
        await verifier.verify("ak_expired")


@pytest.mark.asyncio
async def test_revoked_key_is_invalid() -> None:
    verifier = ClerkApiKeyVerifier(
        FakeApiKeys(result=verify_result(revoked=True)).verify_api_key_async,
        timeout_ms=2000,
    )

    with pytest.raises(InvalidApiKeyError):
        await verifier.verify("ak_revoked")


@pytest.mark.asyncio
async def test_clerk_400_is_invalid() -> None:
    verifier = ClerkApiKeyVerifier(
        FakeApiKeys(error=clerk_error(400)).verify_api_key_async,
        timeout_ms=2000,
    )

    with pytest.raises(InvalidApiKeyError):
        await verifier.verify("ak_bad")


@pytest.mark.asyncio
async def test_clerk_404_is_invalid() -> None:
    verifier = ClerkApiKeyVerifier(
        FakeApiKeys(error=clerk_error(404)).verify_api_key_async,
        timeout_ms=2000,
    )

    with pytest.raises(InvalidApiKeyError):
        await verifier.verify("ak_missing")


@pytest.mark.asyncio
async def test_clerk_500_is_unavailable() -> None:
    verifier = ClerkApiKeyVerifier(
        FakeApiKeys(error=clerk_error(500)).verify_api_key_async,
        timeout_ms=2000,
    )

    with pytest.raises(AuthUnavailableError):
        await verifier.verify("ak_valid")


@pytest.mark.asyncio
async def test_timeout_is_unavailable() -> None:
    verifier = ClerkApiKeyVerifier(
        FakeApiKeys(error=TimeoutError()).verify_api_key_async,
        timeout_ms=2000,
    )

    with pytest.raises(AuthUnavailableError):
        await verifier.verify("ak_valid")


@pytest.mark.asyncio
async def test_transport_error_is_unavailable() -> None:
    verifier = ClerkApiKeyVerifier(
        FakeApiKeys(error=ConnectionError("clerk unreachable")).verify_api_key_async,
        timeout_ms=2000,
    )

    with pytest.raises(AuthUnavailableError):
        await verifier.verify("ak_valid")


@pytest.mark.asyncio
async def test_missing_secret_verifier_is_unavailable() -> None:
    verifier = UnavailableApiKeyVerifier()

    with pytest.raises(AuthUnavailableError):
        await verifier.verify("ak_valid")


@pytest.mark.asyncio
async def test_caches_verified_principal_until_ttl_expires() -> None:
    now = 100.0
    api_keys = FakeApiKeys(result=verify_result(scopes=["api:access"]))
    verifier = ClerkApiKeyVerifier(
        api_keys.verify_api_key_async,
        timeout_ms=2000,
        cache_ttl_seconds=30.0,
        clock=lambda: now,
    )

    first = await verifier.verify("ak_valid")
    now = 129.9
    second = await verifier.verify("ak_valid")
    now = 130.0
    third = await verifier.verify("ak_valid")

    assert first == second == third
    assert api_keys.calls == 2


@pytest.mark.asyncio
async def test_does_not_cache_invalid_or_failed_verifications() -> None:
    api_keys = FakeApiKeys(error=clerk_error(404))
    verifier = ClerkApiKeyVerifier(
        api_keys.verify_api_key_async,
        timeout_ms=2000,
    )

    with pytest.raises(InvalidApiKeyError):
        await verifier.verify("ak_bad")
    with pytest.raises(InvalidApiKeyError):
        await verifier.verify("ak_bad")

    assert api_keys.calls == 2


@pytest.mark.asyncio
async def test_cache_evicts_least_recently_used_entry() -> None:
    api_keys = FakeApiKeys(result=verify_result(scopes=["api:access"]))
    verifier = ClerkApiKeyVerifier(
        api_keys.verify_api_key_async,
        timeout_ms=2000,
        cache_max_size=2,
        clock=lambda: 100.0,
    )

    await verifier.verify("ak_1")
    await verifier.verify("ak_2")
    await verifier.verify("ak_1")
    await verifier.verify("ak_3")
    await verifier.verify("ak_1")
    await verifier.verify("ak_2")

    assert api_keys.calls == 4


@pytest.mark.asyncio
async def test_cache_caps_ttl_to_key_expiration() -> None:
    monotonic_now = 100.0
    wall_now = 1_700_000_000.0
    api_keys = FakeApiKeys(
        result=verify_result(
            scopes=["api:access"],
            expiration=(wall_now + 5.0) * 1000.0,
        )
    )
    verifier = ClerkApiKeyVerifier(
        api_keys.verify_api_key_async,
        timeout_ms=2000,
        cache_ttl_seconds=30.0,
        clock=lambda: monotonic_now,
        wall_clock=lambda: wall_now,
    )

    await verifier.verify("ak_short")
    monotonic_now = 104.9
    await verifier.verify("ak_short")
    monotonic_now = 105.0
    await verifier.verify("ak_short")

    assert api_keys.calls == 2


@pytest.mark.asyncio
async def test_zero_ttl_disables_verification_cache() -> None:
    api_keys = FakeApiKeys(result=verify_result(scopes=["api:access"]))
    verifier = ClerkApiKeyVerifier(
        api_keys.verify_api_key_async,
        timeout_ms=2000,
        cache_ttl_seconds=0.0,
    )

    await verifier.verify("ak_valid")
    await verifier.verify("ak_valid")

    assert api_keys.calls == 2

import time
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from opsdesk_api.core import auth
from opsdesk_api.core.auth import InvalidTokenError, JwksCache, Principal, TokenVerifier
from opsdesk_api.core.config import Settings

from .conftest import ISSUER, ORIGIN, TokenSigner


@pytest.fixture
def verifier(signer: TokenSigner) -> TokenVerifier:
    return TokenVerifier(
        issuer=ISSUER, jwks=JwksCache("https://clerk.test/jwks", signer.fetch), authorized_parties=[ORIGIN]
    )


async def test_a_valid_token_gives_the_caller(verifier: TokenVerifier, signer: TokenSigner) -> None:
    token = signer.token("user_asha", email="  Asha@Example.com ", name=" Asha Rao ")
    assert await verifier.verify(token) == Principal(
        subject="user_asha", email="asha@example.com", email_verified=True, name="Asha Rao"
    )


async def test_missing_profile_claims_are_none_and_unverified(verifier: TokenVerifier, signer: TokenSigner) -> None:
    principal = await verifier.verify(signer.token(email=None, email_verified=None, name=None))
    assert principal == Principal(subject="user_asha", email=None, email_verified=False, name=None)


@pytest.mark.parametrize(
    ("claim", "verified"),
    [(True, True), ("true", True), (False, False), ("{{user.email_verified}}", False), (1, False), ("yes", False)],
)
async def test_email_counts_as_verified_only_when_the_provider_says_so(
    verifier: TokenVerifier, signer: TokenSigner, claim: object, verified: bool
) -> None:
    assert (await verifier.verify(signer.token(email_verified=claim))).email_verified is verified


@pytest.mark.parametrize(
    "claims",
    [
        {"exp": int(time.time()) - 60},
        {"nbf": int(time.time()) + 600},
        {"iss": "https://evil.example.com"},
        {"azp": "https://evil.example.com"},
        {"sub": None},
        {"exp": None},
        {"iss": None},
        {"kid": "unknown-key"},
    ],
    ids=[
        "expired",
        "not-yet-valid",
        "wrong-issuer",
        "wrong-origin",
        "no-subject",
        "no-expiry",
        "no-issuer",
        "unknown-key",
    ],
)
async def test_a_bad_token_is_rejected(verifier: TokenVerifier, signer: TokenSigner, claims: dict[str, Any]) -> None:
    with pytest.raises(InvalidTokenError):
        await verifier.verify(signer.token(**claims))


async def test_a_token_without_azp_is_accepted(verifier: TokenVerifier, signer: TokenSigner) -> None:
    """Clerk leaves azp out for requests without an Origin header (server to server)."""
    assert (await verifier.verify(signer.token(azp=None))).subject == "user_asha"


async def test_a_token_signed_by_someone_else_is_rejected(verifier: TokenVerifier, signer: TokenSigner) -> None:
    impostor = TokenSigner()  # its own key, but it claims our key id
    with pytest.raises(InvalidTokenError):
        await verifier.verify(impostor.token())


async def test_garbage_is_rejected(verifier: TokenVerifier) -> None:
    for token in ("", "not-a-token", "a.b.c"):
        with pytest.raises(InvalidTokenError):
            await verifier.verify(token)


async def test_the_algorithm_is_never_taken_from_the_token(verifier: TokenVerifier, signer: TokenSigner) -> None:
    """Classic forgeries: no signature at all, and an HMAC "signature" made with the public key."""
    payload = jwt.decode(signer.token(), options={"verify_signature": False})
    unsigned = jwt.encode(payload, key="", algorithm="none", headers={"kid": signer.key_id})
    with pytest.raises(InvalidTokenError):
        await verifier.verify(unsigned)

    public_pem = signer.private_key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    header = jwt.utils.base64url_encode(b'{"alg":"HS256","typ":"JWT","kid":"test-key"}')
    body = signer.token().split(".")[1].encode()
    signature = jwt.utils.base64url_encode(
        jwt.algorithms.HMACAlgorithm(jwt.algorithms.HMACAlgorithm.SHA256).sign(header + b"." + body, public_pem)
    )
    with pytest.raises(InvalidTokenError):
        await verifier.verify(b".".join([header, body, signature]).decode())


async def test_the_reason_is_not_told_to_the_client(verifier: TokenVerifier, signer: TokenSigner) -> None:
    with pytest.raises(InvalidTokenError) as raised:
        await verifier.verify(signer.token(iss="https://evil.example.com"))
    assert raised.value.detail is None
    assert raised.value.status == 401


async def test_audience_is_checked_only_when_configured(signer: TokenSigner) -> None:
    strict = TokenVerifier(
        issuer=ISSUER,
        jwks=JwksCache("https://clerk.test/jwks", signer.fetch),
        authorized_parties=[ORIGIN],
        audience="opsdesk-api",
    )
    assert (await strict.verify(signer.token(aud="opsdesk-api"))).subject == "user_asha"
    with pytest.raises(InvalidTokenError):
        await strict.verify(signer.token(aud="another-api"))
    with pytest.raises(InvalidTokenError):
        await strict.verify(signer.token())


async def test_without_an_issuer_every_token_is_rejected(signer: TokenSigner) -> None:
    verifier = TokenVerifier.from_settings(Settings(env="test", _env_file=None), fetch=signer.fetch)
    with pytest.raises(InvalidTokenError, match="not configured"):
        await verifier.verify(signer.token())


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


async def test_keys_are_fetched_once_and_reused(clock: Clock) -> None:
    signer = TokenSigner()
    cache = JwksCache("https://clerk.test/jwks", signer.fetch, clock)
    assert await cache.get(signer.key_id) is not None
    assert await cache.get(signer.key_id) is not None
    assert signer.fetches == 1

    clock.now += auth.JWKS_TTL_SECONDS + 1
    assert await cache.get(signer.key_id) is not None
    assert signer.fetches == 2


async def test_an_unknown_key_refetches_but_not_in_a_flood(clock: Clock) -> None:
    signer = TokenSigner()
    cache = JwksCache("https://clerk.test/jwks", signer.fetch, clock)
    await cache.get(signer.key_id)

    for _ in range(50):  # forged tokens naming keys that do not exist
        assert await cache.get("forged") is None
    assert signer.fetches == 1

    # The provider rotates its key: the new one is picked up after the short wait.
    rotated = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    signer.jwks = {"keys": [{**jwt.algorithms.RSAAlgorithm.to_jwk(rotated.public_key(), as_dict=True), "kid": "new"}]}
    clock.now += auth.JWKS_MIN_REFETCH_SECONDS + 1
    assert await cache.get("new") is not None
    assert await cache.get(signer.key_id) is None
    assert signer.fetches == 2


async def test_a_failed_fetch_keeps_the_keys_we_have(clock: Clock) -> None:
    signer = TokenSigner()
    failing = False

    async def fetch(url: str) -> dict[str, Any]:
        if failing:
            raise ConnectionError("provider is down")
        return await signer.fetch(url)

    cache = JwksCache("https://clerk.test/jwks", fetch, clock)
    assert await cache.get(signer.key_id) is not None
    failing = True
    clock.now += auth.JWKS_TTL_SECONDS + 1
    assert await cache.get(signer.key_id) is not None  # still served from the old set


async def test_fetch_jwks_reads_the_key_set(signer: TokenSigner) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://clerk.test/.well-known/jwks.json"
        return httpx.Response(200, json=signer.jwks)

    fetched = await auth.fetch_jwks("https://clerk.test/.well-known/jwks.json", httpx.MockTransport(handler))
    assert fetched == signer.jwks

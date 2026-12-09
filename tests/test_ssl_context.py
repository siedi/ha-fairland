"""Tests for the bundled intermediate certificate (#125).

api-eu and api-hk send their server certificate twice instead of certificate
plus intermediate, so OpenSSL cannot build the chain. The client adds the
missing intermediate to its trusted certificates and must pass that context
to every request, including the login and the retry after a re-login.
"""

from __future__ import annotations

import asyncio
import hashlib
import ssl
import sys

api = sys.modules["fairland.api"]
ssl_context = sys.modules["fairland.ssl_context"]

# Fingerprint of GeoTrust G2 TLS CN RSA4096 SHA256 2022 CA1, checked against
# both DigiCert's AIA download and the chain api-us still serves.
INTERMEDIATE_SHA256 = "05dc9edc0fddfa975a1432ef806ec780078b5362ad45af76db15c907630db25d"


def test_bundled_intermediate_is_the_geotrust_ca():
    der = ssl.PEM_cert_to_DER_cert(ssl_context.FAIRLAND_INTERMEDIATE_PEM)
    assert hashlib.sha256(der).hexdigest() == INTERMEDIATE_SHA256


def test_context_verifies_and_trusts_the_intermediate():
    context = ssl_context.create_ssl_context()
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
    subjects = [
        dict(field[0] for field in ca["subject"]) for ca in context.get_ca_certs()
    ]
    assert {
        "countryName": "US",
        "organizationName": "DigiCert, Inc.",
        "commonName": "GeoTrust G2 TLS CN RSA4096 SHA256 2022 CA1",
    } in subjects


class _Response:
    def __init__(self, status: int, body: dict) -> None:
        self.status = status
        self._body = body

    def raise_for_status(self) -> None:
        if self.status >= 400:
            raise api.FairlandApiClientAuthenticationError("HTTP error")

    async def json(self) -> dict:
        return self._body

    async def text(self) -> str:
        return str(self._body)


class _Session:
    """Answers login, rejects the first data call with 401, then succeeds."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self._rejected = False

    async def request(self, **kwargs):
        self.calls.append(kwargs)
        if kwargs["url"].endswith("loginByPassword"):
            return _Response(
                200,
                {"code": 200000, "data": {"authorization": "t", "userId": "u"}},
            )
        if not self._rejected:
            self._rejected = True
            return _Response(401, {})
        return _Response(200, {"code": 200000, "msg": "ok", "data": []})


def test_every_request_uses_the_context():
    session = _Session()
    client = api.FairlandApiClient("user", "pw", session=session, region="eu")

    async def run():
        await client.login()
        await client.get_courtyards()

    asyncio.run(run())

    # login, rejected call, re-login, retried call
    assert len(session.calls) == 4
    expected = ssl_context.create_ssl_context()
    assert all(call["ssl"] is expected for call in session.calls)

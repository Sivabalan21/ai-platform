"""Plays Google in tests, without the network. It checks what the real one would check."""

import base64
import hashlib
import json
import secrets
import time
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx2
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from app.auth.google import DISCOVERY_URL

ISSUER = "https://accounts.google.com"
CLIENT_ID = "our-app"
CLIENT_SECRET = "only-for-tests"  # noqa: S105  # pragma: allowlist secret


def new_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


class FakeGoogle:
    def __init__(self) -> None:
        self.key = new_key()
        self.sign_with = self.key  # change this to forge a token
        self.down = False
        self.sends_html = False  # an error page where JSON is expected
        self._logins: dict[str, tuple[dict[str, str], dict[str, Any]]] = {}

    def approve(self, url: str, **claims: Any) -> dict[str, str]:
        """The person logs in at the URL we sent them to. Returns what Google adds to our URL."""
        asked = {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}
        assert asked["client_id"] == CLIENT_ID
        code = secrets.token_urlsafe(16)
        self._logins[code] = (asked, claims)
        return {"code": code, "state": asked["state"]}

    async def handle(self, request: httpx2.Request) -> httpx2.Response:
        if self.down:
            raise httpx2.ConnectError("no network")
        if self.sends_html:
            return httpx2.Response(200, text="<html>Sorry</html>")
        url = str(request.url)
        if url == DISCOVERY_URL:
            return httpx2.Response(
                200,
                json={
                    "issuer": ISSUER,
                    "authorization_endpoint": f"{ISSUER}/o/oauth2/v2/auth",
                    "token_endpoint": "https://oauth2.googleapis.com/token",
                    "jwks_uri": "https://www.googleapis.com/oauth2/v3/certs",
                    "id_token_signing_alg_values_supported": ["RS256"],
                },
            )
        if url.endswith("/certs"):
            public = json.loads(RSAAlgorithm.to_jwk(self.key.public_key()))
            key = {**public, "kid": "1", "use": "sig", "alg": "RS256"}
            return httpx2.Response(200, json={"keys": [key]})
        return self._swap_code(request)

    def _swap_code(self, request: httpx2.Request) -> httpx2.Response:
        sent = {key: values[0] for key, values in parse_qs(request.content.decode()).items()}
        login = self._logins.pop(sent.get("code", ""), None)  # a code works once
        basic = base64.b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()
        if login is None or request.headers.get("Authorization") != f"Basic {basic}":
            return httpx2.Response(400, json={"error": "invalid_grant"})
        asked, claims = login
        digest = hashlib.sha256(sent["code_verifier"].encode()).digest()
        assert base64.urlsafe_b64encode(digest).decode().rstrip("=") == asked["code_challenge"]
        assert sent["redirect_uri"] == asked["redirect_uri"]

        now = int(time.time())
        everything = {
            "iss": ISSUER,
            "aud": CLIENT_ID,
            "iat": now,
            "exp": now + 3600,
            "nonce": asked["nonce"],
            "email_verified": True,
            **claims,
        }
        id_token = jwt.encode(everything, self.sign_with, algorithm="RS256", headers={"kid": "1"})
        return httpx2.Response(
            200,
            json={
                "access_token": "unused",
                "token_type": "Bearer",
                "expires_in": 3600,
                "id_token": id_token,
            },
        )

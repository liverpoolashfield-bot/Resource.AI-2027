"""Zero trust: JWT/OIDC verification, per-request authorization, service HMAC."""
from __future__ import annotations

import hashlib
import hmac
import os
import time

import jwt
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from ..governance.rbac_abac import PolicyEngine, Resource, Subject


class AuthError(Exception):
    pass


def secret_from_env(name: str) -> str:
    """Secrets come only from the environment; fail closed if missing."""
    val = os.environ.get(name)
    if not val:
        raise AuthError(f"required secret {name} is not set")
    return val


class TokenVerifier:
    """Verifies JWTs. `key` is a shared secret (HS256) or a PEM/JWK public key (RS256, ...)."""

    def __init__(self, key, issuer: str, audience: str, algorithms: list[str] | None = None):
        self.key, self.issuer, self.audience = key, issuer, audience
        self.algorithms = algorithms or ["HS256"]
        if "none" in [a.lower() for a in self.algorithms]:
            raise ValueError("unsigned tokens are never accepted")

    def verify(self, token: str) -> Subject:
        try:
            claims = jwt.decode(
                token, self.key, algorithms=self.algorithms, issuer=self.issuer,
                audience=self.audience, options={"require": ["exp", "iss", "aud", "sub"]},
            )
        except jwt.PyJWTError as e:
            raise AuthError(str(e)) from e
        roles = set(claims.get("roles", []))
        attrs = {k: claims[k] for k in ("clearance", "projects", "regions") if k in claims}
        return Subject(claims["sub"], roles, attrs)


def sign_request(secret: str, method: str, path: str, body: bytes, ts: int | None = None) -> dict:
    """`path` includes the query string, e.g. "/facts?subject=a&as_of=2024-01-01"."""
    ts = int(time.time()) if ts is None else ts
    sig = _mac(secret, method, path, body, ts)
    return {"X-Service-Timestamp": str(ts), "X-Service-Signature": sig}


def _mac(secret: str, method: str, path: str, body: bytes, ts: int) -> str:
    msg = f"{method.upper()}\n{path}\n{ts}\n".encode() + hashlib.sha256(body).hexdigest().encode()
    return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()


class ReplayCache:
    """Remembers accepted signatures for the skew window so a request cannot be replayed.

    In-process only: with several workers each keeps its own cache (see docs/governance.md).
    """

    def __init__(self, ttl: int = 600) -> None:
        self.ttl, self._seen = ttl, {}

    def check_and_add(self, sig: str, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        self._seen = {k: t for k, t in self._seen.items() if now - t < self.ttl}
        if sig in self._seen:
            return False
        self._seen[sig] = now
        return True


def verify_service_request(secret: str, method: str, path: str, body: bytes, headers: dict,
                           max_skew: int = 300, now: int | None = None,
                           replay: ReplayCache | None = None) -> None:
    """`path` must include the query string ("/search?q=x"), which the MAC covers."""
    try:
        ts = int(headers["X-Service-Timestamp"])
        sig = headers["X-Service-Signature"]
    except (KeyError, ValueError) as e:
        raise AuthError("missing or invalid service signature headers") from e
    if abs((int(time.time()) if now is None else now) - ts) > max_skew:
        raise AuthError("stale service request")
    if not hmac.compare_digest(sig, _mac(secret, method, path, body, ts)):
        raise AuthError("bad service signature")
    if replay is not None and not replay.check_and_add(sig):
        raise AuthError("replayed service request")


_ACTIONS = {"GET": "read", "HEAD": "read", "POST": "write", "PUT": "write",
            "PATCH": "write", "DELETE": "delete"}


class ZeroTrustMiddleware(BaseHTTPMiddleware):
    """Every request needs a valid bearer token (or a valid service HMAC) and passes the policy.

    The resource type is the first path segment. Paths in `public_paths` skip authn.
    """

    def __init__(self, app, verifier: TokenVerifier, policy: PolicyEngine,
                 service_secret: str | None = None, public_paths: tuple[str, ...] = ("/health",)):
        super().__init__(app)
        self.verifier, self.policy = verifier, policy
        self.service_secret, self.public_paths = service_secret, public_paths
        self.replay = ReplayCache()

    async def dispatch(self, request, call_next):
        if request.url.path in self.public_paths:
            return await call_next(request)
        try:
            auth = request.headers.get("authorization", "")
            if auth.lower().startswith("bearer "):
                subject = self.verifier.verify(auth[7:])
            elif self.service_secret and "x-service-signature" in request.headers:
                target = request.url.path + (
                    f"?{request.url.query}" if request.url.query else "")
                verify_service_request(self.service_secret, request.method, target,
                                       await request.body(), dict(request.headers) | {
                                           "X-Service-Timestamp": request.headers.get(
                                               "x-service-timestamp", ""),
                                           "X-Service-Signature": request.headers[
                                               "x-service-signature"]},
                                       replay=self.replay)
                subject = Subject("service", {"service"})
            else:
                raise AuthError("missing credentials")
        except AuthError as e:
            return JSONResponse({"detail": str(e)}, status_code=401)
        rtype = request.url.path.strip("/").split("/")[0] or "root"
        action = _ACTIONS.get(request.method, "write")
        if rtype == "proposals" and request.method == "POST" and request.url.path.rstrip(
                "/").endswith(("/approve", "/reject")):
            action = "approve"  # reviewing is a distinct permission from submitting
        if not self.policy.decide(subject, Resource(rtype), action).allowed:
            return JSONResponse({"detail": "forbidden"}, status_code=403)
        request.state.subject = subject
        return await call_next(request)

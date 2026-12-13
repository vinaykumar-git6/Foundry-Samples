"""In-code Microsoft Entra ID JWT validation (Azure Container Apps built-in auth is deliberately NOT used).

A request is accepted only when its bearer token:
  * is signed by a current Entra signing key of the configured tenant (JWKS, RS256 only),
  * has a valid issuer (v1 or v2 form) and tenant (tid),
  * is addressed to this API (aud = app ID or api://app ID),
  * is within its validity window (exp / nbf, small clock skew),
  * carries the application role REQUIRED_ROLE (app-only token, e.g. API Management's managed identity),
  * was requested by an allowed caller (azp / appid in ALLOWED_CALLER_APP_IDS) - pins the API to APIM.
"""

import os
from dataclasses import dataclass, field

import jwt
from fastapi import HTTPException, Request

LEEWAY_SECONDS = 60


@dataclass(frozen=True)
class AuthSettings:
    tenant_id: str
    api_app_id: str
    required_role: str = "Customers.Read.All"
    allowed_caller_app_ids: frozenset = field(default_factory=frozenset)

    @property
    def audiences(self):
        return [self.api_app_id, f"api://{self.api_app_id}"]

    @property
    def issuers(self):
        return [
            f"https://login.microsoftonline.com/{self.tenant_id}/v2.0",
            f"https://sts.windows.net/{self.tenant_id}/",
        ]

    @property
    def jwks_uri(self):
        return f"https://login.microsoftonline.com/{self.tenant_id}/discovery/v2.0/keys"

    @classmethod
    def from_env(cls):
        callers = {c.strip().lower() for c in os.environ.get("ALLOWED_CALLER_APP_IDS", "").split(",") if c.strip()}
        if not callers:
            raise RuntimeError("ALLOWED_CALLER_APP_IDS must list at least one client app ID (API Management's identity).")
        return cls(
            tenant_id=os.environ["ENTRA_TENANT_ID"],
            api_app_id=os.environ["ENTRA_API_APP_ID"],
            required_role=os.environ.get("REQUIRED_ROLE", "Customers.Read.All"),
            allowed_caller_app_ids=frozenset(callers),
        )


class AuthError(Exception):
    def __init__(self, status, error, description):
        super().__init__(description)
        self.status, self.error, self.description = status, error, description


def _unauthorized(description):
    return AuthError(401, "invalid_token", description)


def validate_token(token, settings, signing_key):
    """Return the validated claims or raise AuthError. `signing_key` is the public key for the token's kid."""
    try:
        claims = jwt.decode(
            token,
            key=signing_key,
            algorithms=["RS256"],
            audience=settings.audiences,
            issuer=settings.issuers,
            leeway=LEEWAY_SECONDS,
            options={"require": ["exp", "iat", "iss", "aud", "tid"]},
        )
    except jwt.ExpiredSignatureError:
        raise _unauthorized("The token has expired.")
    except jwt.InvalidTokenError as error:
        raise _unauthorized(f"The token is invalid: {type(error).__name__}.")

    if claims.get("tid", "").lower() != settings.tenant_id.lower():
        raise _unauthorized("The token was issued for another tenant.")

    roles = claims.get("roles") or []
    if settings.required_role not in roles:
        raise AuthError(403, "insufficient_scope", f"The application role '{settings.required_role}' is required.")

    caller = (claims.get("azp") or claims.get("appid") or "").lower()
    if caller not in settings.allowed_caller_app_ids:
        raise AuthError(403, "insufficient_scope", "The calling application is not allowed to call this API.")
    return claims


class EntraTokenValidator:
    """FastAPI dependency: extracts the bearer token, resolves its signing key from the tenant JWKS, validates it."""

    def __init__(self, settings, jwk_client=None):
        self.settings = settings
        # PyJWKClient caches keys and refreshes them when an unknown kid appears (key rollover).
        self.jwk_client = jwk_client or jwt.PyJWKClient(settings.jwks_uri, cache_keys=True, lifespan=3600)

    def __call__(self, request: Request):
        header = request.headers.get("Authorization", "")
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise _http(_unauthorized("A bearer token is required."))
        try:
            key = self.jwk_client.get_signing_key_from_jwt(token).key
        except (jwt.PyJWKClientError, jwt.DecodeError):
            raise _http(_unauthorized("The token signing key could not be resolved."))
        try:
            return validate_token(token, self.settings, key)
        except AuthError as error:
            raise _http(error)


def _http(error):
    challenge = f'Bearer error="{error.error}", error_description="{error.description}"'
    return HTTPException(status_code=error.status, detail=error.description, headers={"WWW-Authenticate": challenge})

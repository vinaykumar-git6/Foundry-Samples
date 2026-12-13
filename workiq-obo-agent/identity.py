"""Pure identity helper (no I/O) so it can be unit-tested."""

import base64
import json


def upn_from_access_token(token: str) -> str | None:
    """Return the user principal name from an Entra access token, or None for app/service-principal tokens."""
    try:
        payload = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError):
        return None
    return claims.get("upn") or claims.get("preferred_username") or claims.get("unique_name")

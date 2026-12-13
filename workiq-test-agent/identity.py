"""Pure identity helpers (no I/O) so they can be unit-tested."""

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


def upn_from_workiq_me(fetch_result_text: str) -> str | None:
    """Extract userPrincipalName from a Work IQ `fetch` result for `/me`."""
    try:
        results = json.loads(fetch_result_text).get("results", [])
    except ValueError:
        return None
    for item in results:
        upn = (item.get("data") or {}).get("userPrincipalName")
        if upn:
            return upn
    return None


def check_same_user(expected: str | None, actual: str | None) -> None:
    """Fail closed unless Work IQ is acting as exactly the expected user (case-insensitive)."""
    if not expected:
        raise RuntimeError("Could not determine the signed-in user. Run `az login` as a user or set WORKIQ_ACCOUNT.")
    if not actual or actual.casefold() != expected.casefold():
        raise RuntimeError(
            f"Work IQ is acting as '{actual}', not the expected user '{expected}'. "
            f"Sign that user in to Work IQ first:  npx -y @microsoft/workiq auth login --account {expected}"
        )

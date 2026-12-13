export function operationPayload(operation, account = "") {
  if (!["list_accounts", "list_containers", "inspect_account"].includes(operation)) {
    throw new Error("Choose a supported read-only operation.");
  }
  const name = account.trim();
  if (operation !== "list_accounts" && !/^[a-z0-9]{3,24}$/.test(name)) {
    throw new Error("Enter a storage account name: 3-24 lowercase letters or digits.");
  }
  return operation === "list_accounts" ? { operation } : { operation, account: name };
}

export function identityDetails(account) {
  if (!account) return "Not signed in";
  return `${account.name || account.username}\n${account.username}\nTenant: ${account.tenantId}\nUser object: ${account.localAccountId}`;
}

export async function readJson(response) {
  let data;
  try {
    data = await response.json();
  } catch {
    throw new Error(`The local server returned an invalid response (HTTP ${response.status}).`);
  }
  if (!response.ok) {
    throw new Error(data.error || `Request failed (HTTP ${response.status}).`);
  }
  return data;
}

export function describeAuthError(error) {
  const code = error?.errorCode;
  if (code === "user_cancelled") return "Sign-in was cancelled. No storage operation was performed.";
  if (code === "timed_out") return "The sign-in window timed out. Click Sign in again and finish the Microsoft login in the popup.";
  if (code === "popup_window_error" || code === "empty_window_error") {
    return "Allow popups for localhost, then try signing in again.";
  }
  if (code === "interaction_required" || code === "consent_required") {
    return "Sign in again. If consent is blocked, ask your Entra admin to complete step 3.";
  }
  return code
    ? `Sign-in failed (${code}). Check the tenant, SPA redirect URI and admin consent.`
    : "Sign-in failed. Check connectivity, browser popup settings and Entra configuration.";
}

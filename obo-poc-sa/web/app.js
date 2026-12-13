import { BrowserCacheLocation, InteractionRequiredAuthError, PublicClientApplication } from "@azure/msal-browser";
import { describeAuthError, identityDetails, operationPayload, readJson } from "./app-logic.js";

const byId = (id) => document.getElementById(id);
const operationButtons = [...document.querySelectorAll("[data-operation]")];
let auth, config, busy = false;

function showError(message) {
  byId("error").textContent = message;
  byId("error").hidden = !message;
}

function updateControls() {
  const account = auth?.getActiveAccount();
  byId("identity").textContent = identityDetails(account);
  byId("identity-dot").classList.toggle("connected", !!account);
  byId("sign-in").disabled = busy || !auth;
  byId("sign-in").textContent = account ? "Switch Microsoft account" : "Sign in with Microsoft";
  byId("sign-out").hidden = !account;
  byId("sign-out").disabled = busy;
  byId("account").disabled = busy;
  operationButtons.forEach((button) => { button.disabled = busy || !account; });
  byId("results-panel").setAttribute("aria-busy", String(busy));
}

function clearResults() {
  byId("answer").textContent = "Choose an operation to read storage using the signed-in identity.";
  byId("tools").textContent = "No operation has run yet.";
  byId("response-id").textContent = "";
  byId("result-state").textContent = "Ready";
}

async function signIn() {
  showError("");
  busy = true;
  updateControls();
  try {
    const result = await auth.loginPopup({ scopes: [config.scope], prompt: "select_account" });
    auth.setActiveAccount(result.account);
    clearResults();
    byId("status").textContent = "Signed in. All storage requests will use this identity.";
  } catch (error) {
    showError(describeAuthError(error));
  } finally {
    busy = false;
    updateControls();
  }
}

async function runOperation(operation) {
  showError("");
  let payload;
  try {
    payload = operationPayload(operation, byId("account").value);
  } catch (error) {
    showError(error.message);
    byId("account").focus();
    return;
  }
  const account = auth.getActiveAccount();
  if (!account || busy) return;
  busy = true;
  updateControls();
  clearResults();
  byId("result-state").textContent = "Running";
  byId("status").textContent = "Acquiring your agent token...";
  try {
    let result;
    try {
      result = await auth.acquireTokenSilent({ account, scopes: [config.scope] });
    } catch (error) {
      if (error instanceof InteractionRequiredAuthError) {
        throw new Error("Your session needs interaction. Click Sign in with Microsoft, then retry.");
      }
      throw new Error(describeAuthError(error));
    }
    if (result.account?.homeAccountId !== account.homeAccountId) {
      throw new Error("The token identity changed. Sign in again before running an operation.");
    }
    byId("status").textContent = "Calling Foundry > Azure MCP > Storage on your behalf. This can take up to two minutes.";
    const data = await fetch("/api/operations", {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${result.accessToken}` },
      body: JSON.stringify(payload),
      signal: AbortSignal.timeout(135_000),
    }).then(readJson);
    byId("result-state").textContent = data.status === "success" ? "Completed" : "Needs attention";
    byId("status").textContent = data.message;
    byId("answer").textContent = data.answer;
    byId("tools").textContent = JSON.stringify(data.tools, null, 2);
    byId("response-id").textContent = data.responseId ? `Response: ${data.responseId}` : "";
    if (data.status !== "success") showError(data.message);
  } catch (error) {
    byId("result-state").textContent = "Failed";
    byId("status").textContent = "The operation did not complete.";
    byId("answer").textContent = "No verified result.";
    showError(error.name === "TimeoutError" ? "The operation timed out. Try again." : error.message);
  } finally {
    busy = false;
    updateControls();
  }
}

byId("sign-in").addEventListener("click", signIn);
byId("sign-out").addEventListener("click", async () => {
  busy = true;
  updateControls();
  showError("");
  try {
    await auth.clearCache();
    auth.setActiveAccount(null);
    clearResults();
    byId("status").textContent = "App sign-in cleared. Your Azure Portal session is unchanged.";
  } catch (error) {
    showError(describeAuthError(error));
  } finally {
    busy = false;
    updateControls();
  }
});
operationButtons.forEach((button) => {
  button.addEventListener("click", () => runOperation(button.dataset.operation));
});

async function initialize() {
  try {
    config = await fetch("/api/config").then(readJson);
    if (location.origin !== new URL(config.redirectUri).origin) {
      throw new Error(`Open ${new URL(config.redirectUri).origin} to use the registered sign-in redirect.`);
    }
    auth = new PublicClientApplication({
      auth: {
        clientId: config.clientAppId,
        authority: `https://login.microsoftonline.com/${config.tenantId}`,
        redirectUri: config.redirectUri,
      },
      cache: { cacheLocation: BrowserCacheLocation.MemoryStorage },
    });
    await auth.initialize();
    byId("account").value = config.storageAccount;
    for (const [label, value] of [
      ["Agent", config.agentName], ["Subscription", config.subscriptionId], ["Tenant", config.tenantId],
    ]) {
      const term = document.createElement("dt");
      const description = document.createElement("dd");
      term.textContent = label;
      description.textContent = value;
      byId("environment").append(term, description);
    }
    byId("status").textContent = "Ready. Sign in with the same Microsoft account you use in Azure Portal.";
    updateControls();
  } catch (error) {
    auth = undefined;
    byId("result-state").textContent = "Setup needed";
    byId("status").textContent = "The local app could not initialize.";
    showError(error.message);
    updateControls();
  }
}

initialize();

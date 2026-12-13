import { broadcastResponseToMainFrame } from "@azure/msal-browser/redirect-bridge";

broadcastResponseToMainFrame().catch(() => {
  document.getElementById("status").textContent =
    "Sign-in could not return to the app. Close this window and retry from localhost.";
});

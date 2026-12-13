import assert from "node:assert/strict";
import test from "node:test";
import { describeAuthError, identityDetails, operationPayload, readJson } from "./app-logic.js";

test("list accounts does not send an unnecessary account value", () => {
  assert.deepEqual(operationPayload("list_accounts", "ignored"), { operation: "list_accounts" });
});

test("container and inspection operations require valid storage account names", () => {
  for (const operation of ["list_containers", "inspect_account"]) {
    assert.deepEqual(operationPayload(operation, "  storage123 "), { operation, account: "storage123" });
    for (const name of ["", "ab", "UPPERCASE", "name-with-dashes", "x".repeat(25), "<script>"]) {
      assert.throws(() => operationPayload(operation, name), /storage account name/);
    }
  }
});

test("unknown and write operations are rejected", () => {
  for (const operation of ["delete", "upload", "freeform", "", "__proto__"]) {
    assert.throws(() => operationPayload(operation, "storage123"), /read-only/);
  }
});

test("identity uses the actual signed-in account", () => {
  assert.equal(identityDetails(null), "Not signed in");
  assert.match(identityDetails({
    name: "Test User", username: "test@example.invalid", tenantId: "tenant", localAccountId: "user-oid",
  }), /User object: user-oid/);
});

test("API failures and malformed responses cannot look like success", async () => {
  await assert.rejects(readJson(new Response('{"error":"Access denied"}', { status: 403 })), /Access denied/);
  await assert.rejects(readJson(new Response("<html>", { status: 502 })), /invalid response/);
  assert.deepEqual(await readJson(new Response('{"status":"success"}')), { status: "success" });
});

test("auth errors do not echo raw provider messages or tokens", () => {
  assert.match(describeAuthError({ errorCode: "user_cancelled" }), /cancelled/);
  assert.match(describeAuthError({ errorCode: "timed_out" }), /timed out/);
  assert.match(describeAuthError({ errorCode: "popup_window_error" }), /popups/);
  assert.match(describeAuthError({ errorCode: "consent_required" }), /admin/);
  assert.doesNotMatch(describeAuthError({ message: "private token data" }), /private token data/);
});

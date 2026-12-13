"use strict";

const $ = (id) => document.getElementById(id);

async function api(path, body) {
  const response = await fetch(path, body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({ error: `HTTP ${response.status}` }));
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  return data;
}

function showIdentity(state) {
  const body = $("claims").querySelector("tbody");
  body.replaceChildren();
  $("claims").hidden = false;
  const t = state.token;
  const rows = [
    ["aud (MCP server app)", t.aud], ["roles (app role)", (t.roles || []).join(", ")],
    ["azp / appid (client app)", t.clientApp], ["token type", t.tokenType],
    ["iss", t.issuer], ["ver", t.tokenVersion], ["expires (UTC)", t.expires],
  ];
  for (const [name, value] of rows) {
    const tr = document.createElement("tr");
    const th = document.createElement("th");
    const td = document.createElement("td");
    th.textContent = name;
    td.textContent = value ?? "";
    tr.append(th, td);
    body.append(tr);
  }
}

function showResult(result) {
  $("result").hidden = false;
  const badge = $("status");
  badge.textContent = result.status === "success" ? `answered from MCP in ${result.seconds}s` : result.status;
  badge.className = `badge ${result.status === "success" ? "ok" : "warn"}`;
  $("answer").textContent = result.answer;
  const list = $("tools");
  list.replaceChildren();
  for (const tool of result.tools) {
    const li = document.createElement("li");
    const title = document.createElement("div");
    title.className = "tool";
    title.textContent = `${tool.name}(${typeof tool.arguments === "string" ? tool.arguments : JSON.stringify(tool.arguments)})`;
    const pre = document.createElement("pre");
    pre.textContent = tool.error ? `ERROR: ${tool.error}` : tool.result;
    if (tool.error) pre.className = "error";
    li.append(title, pre);
    list.append(li);
  }
  if (!result.tools.length) {
    const li = document.createElement("li");
    li.textContent = "No MCP tool was called.";
    list.append(li);
  }
}

function showError(message) {
  $("result").hidden = false;
  $("status").textContent = "error";
  $("status").className = "badge warn";
  $("answer").textContent = message;
  $("tools").replaceChildren();
}

async function busy(button, label, work) {
  const original = button.textContent;
  button.disabled = true;
  button.textContent = label;
  try { await work(); } finally { button.disabled = false; button.textContent = original; }
}

document.addEventListener("DOMContentLoaded", async () => {
  const loadIdentity = async () => {
    try {
      const me = await api("/api/me");
      $("model").textContent = me.model;
      showIdentity(me);
    } catch (error) { showError(error.message); }
  };
  await loadIdentity();
  $("refresh").addEventListener("click", () => busy($("refresh"), "Refreshing...", loadIdentity));

  for (const chip of document.querySelectorAll(".chip")) {
    chip.addEventListener("click", () => { $("question").value = chip.textContent; });
  }

  $("ask").addEventListener("submit", (event) => {
    event.preventDefault();
    busy($("send"), "Thinking...", async () => {
      try { showResult(await api("/api/ask", { question: $("question").value })); } catch (error) { showError(error.message); }
    });
  });
});

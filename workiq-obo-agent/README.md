# workiq-obo-agent: Foundry prompt agent + Work IQ MCP (Foundry Tools)

A **Microsoft Foundry prompt agent** that answers questions about the signed-in user's Microsoft 365 work data
(mail, calendar, Teams chats, files, people) by calling the **Work IQ MCP server** through a **Foundry Tools**
connection. Every Work IQ request runs **on behalf of the signed-in user** and honors their Microsoft 365
permissions, sensitivity labels and tenant policy.

> **Status: guideline only — nothing here has been executed.** The code follows the Microsoft Learn samples,
> but it hasn't been run against a tenant. A read-only check on 2026-11-11 found the **Work IQ service
> principal is not yet provisioned** in the lab tenant (Step 1).

This is a copy of [workiq-test-agent](../workiq-test-agent/README.md), changed from a *local* agent to a
*Foundry-hosted* one:

| | [workiq-test-agent](../workiq-test-agent/README.md) | **workiq-obo-agent** (this project) |
|---|---|---|
| Agent | Local Microsoft Agent Framework agent (`agent.py` runs the tool loop) | **Foundry prompt agent** (Foundry runs the tool loop) |
| Work IQ MCP server | Local process: `npx @microsoft/workiq mcp` over stdio | **Remote**: `https://workiq.svc.cloud.microsoft/mcp`, added from the **Foundry Tools catalog** |
| User's Work IQ token | Cached by the Work IQ CLI on this machine | Held by Foundry Agent Service per user and per connection (OAuth identity passthrough) |
| Node.js / npx | Required | Not needed |
| Works in Foundry portal / other channels | No | Yes (the agent lives in the project) |

See [ARCHITECTURE.md](ARCHITECTURE.md) for diagrams and the identity flow.

| File | Purpose |
|---|---|
| [agent.py](agent.py) | `deploy`: creates the prompt agent version with the Work IQ MCP tool. `ask`: calls the agent and handles consent and tool approval |
| [identity.py](identity.py) / [test_identity.py](test_identity.py) | Reads the caller's UPN from the `az login` token; refuses service-principal sign-ins |
| [.env.example](.env.example) | Non-secret settings (project endpoint, model, agent name, connection ID). Copy to `.env` (gitignored) and fill in |
| [requirements.txt](requirements.txt) | Pinned Python dependencies |

---

## 1. How it works (in one paragraph)

You create a **Work IQ MCP** connection in the Foundry project (Tools → Catalog). It uses **OAuth identity
passthrough** with your own Entra app registration and the delegated scope
`api://workiq.svc.cloud.microsoft/WorkIQAgent.Ask`. The prompt agent references that connection in an `mcp`
tool. The first time a user calls the agent, Foundry returns an **`oauth_consent_request`** with a
`consent_link`; the user signs in once, and from then on Foundry calls Work IQ with **that user's** token.
Work IQ applies the user's Microsoft 365 permissions.

> **"OBO" here means "on behalf of the user", via OAuth passthrough.** It isn't the Entra token-exchange
> (on-behalf-of grant) used in [obo-poc-sa](../obo-poc-sa/README.md). For that variant — no client secret, no
> second sign-in, agent identity in the token — see [obo-poc-workiq](../obo-poc-workiq/README.md)
> (`AgentOnBehalfOfUser`, preview).

---

## 2. Prerequisites

| Requirement | Who / why |
|---|---|
| Foundry project with a deployed model that supports the MCP tool | `<foundry-account> / <foundry-project>`, `gpt-5.2` |
| **Global Administrator** (one-time, activate just in time through PIM) | Provision the Work IQ service principal and grant admin consent for `WorkIQAgent.Ask` (Steps 1–2). Required by the Work IQ docs |
| **Foundry Project Manager** on the project | Create the Work IQ MCP connection (Step 3) |
| **Foundry User** on the project | Developer who deploys the agent (Step 5); Microsoft's quickstart also lists it for the agent's runtime identity |
| **Foundry Agent Consumer** (least privilege) or Foundry User on the project | Every **user** who calls the agent — required for OAuth identity passthrough |
| **Copilot Credits** usage-based billing, with Work IQ in the spending policy | Work IQ API billing. Microsoft's quickstart also lists a **Microsoft 365 Copilot licence** per calling user — confirm which applies in your tenant |
| Same tenant | The user's Entra tenant must match the Foundry project's tenant (no cross-tenant exchange) |
| Python 3.10+, Azure CLI | Run `agent.py` |

---

## 3. Step by step

### Step 1 — Enable Work IQ in the tenant (Global Administrator, one-time)

Creates the Work IQ service principal (app ID `fdcc1f02-fc51-4226-8753-f668596af7f7`) so the tenant can issue
tokens for it. Without it, **Work IQ** doesn't appear when you add API permissions.

```powershell
az login --tenant '<tenant-id>'
az ad sp create --id fdcc1f02-fc51-4226-8753-f668596af7f7      # "already exists" is fine
```

Graph Explorer alternative: `POST https://graph.microsoft.com/v1.0/servicePrincipals` with
`{ "appId": "fdcc1f02-fc51-4226-8753-f668596af7f7" }`.
Also set up Copilot Credits billing (Copilot Studio usage-based billing plan with an Azure subscription and
resource group). Source: [Enable your tenant for Work IQ](https://learn.microsoft.com/microsoft-365/copilot/extensibility/work-iq/enable-work-iq).

### Step 2 — Entra app registration for the OAuth connection (Global Administrator for consent)

In the [Microsoft Entra admin center](https://entra.microsoft.com):

1. **Entra ID → App registrations → New registration**
   - Name: `workiq-obo-agent-oauth`
   - Supported account types: **Single tenant**
   - Redirect URI: leave empty for now (added in Step 4) → **Register**.
2. Copy the **Application (client) ID** and **Directory (tenant) ID**.
3. **Certificates & secrets → New client secret** — short expiry (for example 90 days). Copy the value
   **straight into the Foundry connection form in Step 3**. Don't save it in a file, `.env`, chat or ticket.
4. **API permissions → Add a permission → APIs my organization uses → Work IQ → Delegated permissions →
   `WorkIQAgent.Ask` → Add permissions.** You can remove the default Microsoft Graph `User.Read`.
5. **Grant admin consent for \<tenant\>** → status **Granted**.

### Step 3 — Create the Work IQ MCP connection from the Foundry Tools catalog (Foundry Project Manager)

1. Open the project in [Microsoft Foundry](https://ai.azure.com/nextgen).
2. Left navigation **Tools** → **Tools** tab → **Connect a tool** → **Catalog** tab.
3. Search **Work IQ MCP** → select it → **Create**.
4. Endpoint: `https://workiq.svc.cloud.microsoft/mcp` (the MCP endpoint, **not** the A2A endpoint).
5. OAuth settings:

   | Field | Value |
   |---|---|
   | Client ID | Application (client) ID from Step 2 |
   | Client secret | Secret value from Step 2 |
   | Authorization URL | `https://login.microsoftonline.com/<tenant-id>/oauth2/v2.0/authorize` |
   | Token URL | `https://login.microsoftonline.com/<tenant-id>/oauth2/v2.0/token` |
   | Refresh URL | `https://login.microsoftonline.com/<tenant-id>/oauth2/v2.0/token` |
   | Scopes | `api://workiq.svc.cloud.microsoft/WorkIQAgent.Ask offline_access` (space-separated; `offline_access` enables refresh) |

6. **Save**. Copy two values:
   - the **OAuth redirect URL** Foundry shows (for Step 4);
   - the connection's **resource ID** (`/subscriptions/…/accounts/<account>/projects/<project>/connections/<name>`)
     → put it in `.env` (copied from `.env.example`) as `WORK_IQ_MCP_CONNECTION_ID`.

The secret is stored in the project connection. Anyone with access to the project can use the connection, so
keep project access tight.

### Step 4 — Add Foundry's redirect URL to the app registration

**App registrations → workiq-obo-agent-oauth → Authentication → Add a platform → Web** → paste the OAuth
redirect URL from Step 3 → **Configure**. (Web platform, because Foundry's backend redeems the code with the
client secret.)

### Step 5 — Create the prompt agent

**Option A — portal:** **Agents → New agent** (prompt agent) → name `workiq-obo-agent`, model `gpt-5.2`,
instructions from `INSTRUCTIONS` in [agent.py](agent.py) → **Add tool → Work IQ MCP** → select the Step 3
connection → allow only the **`ask`** tool → approval: **require approval** (recommended) → **Save / publish**.

**Option B — this project:**

```powershell
cd workiq-obo-agent
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env                   # then fill in your values (.env is gitignored)
az login --tenant '<tenant-id>'               # a user with Foundry User on the project
.\.venv\Scripts\python.exe agent.py deploy    # -> Published prompt agent workiq-obo-agent version N
```

`deploy` creates a new agent version with one `mcp` tool:

| Property | Value | Why |
|---|---|---|
| `server_label` | `workiq` | Name the client checks before approving |
| `server_url` | `https://workiq.svc.cloud.microsoft/mcp` | GA MCP endpoint |
| `project_connection_id` | `WORK_IQ_MCP_CONNECTION_ID` | Uses the OAuth connection (and its per-user tokens) |
| `allowed_tools` | `["ask"]` | Read-only least privilege; the live `tools/list` is authoritative |
| `require_approval` | `always` | The client approves only `workiq.ask` and refuses anything else |

### Step 6 — Give users access to the agent

Assign **Foundry Agent Consumer** on the project to each user or group who will call the agent (Foundry User
also works but is meant for developers). Each user also needs the Work IQ billing/licensing from section 2.

### Step 7 — Call the agent and complete consent (first time per user)

```powershell
.\.venv\Scripts\python.exe agent.py ask "What meetings do I have today? Just subject and time."
```

Expected flow:

```text
Foundry caller (az login): admin@contoso.com
User: What meetings do I have today? Just subject and time.
Work IQ needs your authorization. Open this link and sign in as the SAME user as az login:
  https://logic-swedencentral-001.consent.azure-apihub.net/login?data=...
Press Enter after the confirmation page appears...
Approving workiq.ask
Work IQ tools called: ['ask (error=None)']
Agent: - 10:00 AM  Weekly sync ...
```

- The consent link appears only on a user's **first** use of this connection. Foundry stores the user's
  authorization; later calls go straight to the answer.
- In the sign-in window, pick the **same account as `az login`**. Foundry ties the authorization to the
  caller, but the browser account picker could sign in someone else (the original
  [workiq-test-agent](../workiq-test-agent/README.md) hit exactly this mix-up). Check it in Step 8.
- If the user declines consent, the tool call fails and the agent reports an error.
- The **Foundry portal playground** also works for this path: it shows the consent link in the chat.

### Step 8 — Verify

| Check | How | Expected |
|---|---|---|
| Work IQ provisioned | `az ad sp show --id fdcc1f02-fc51-4226-8753-f668596af7f7 --query displayName -o tsv` | A display name |
| App consent | App registrations → workiq-obo-agent-oauth → API permissions | `WorkIQAgent.Ask` **Granted** |
| Connection | Foundry → Tools → the Work IQ MCP connection | Target `…/mcp`, OAuth configured |
| Agent | Foundry → Agents → workiq-obo-agent | `mcp` tool with the connection, `ask` only |
| Right user | Entra ID → **Sign-in logs → User sign-ins (interactive)**, filter on the user | Sign-in to **workiq-obo-agent-oauth** by the **same user** as `az login` |
| Grounded answer | `agent.py ask …` output | `Work IQ tools called: ['ask (error=None)']` |

### Step 9 — Unit tests (offline)

```powershell
.\.venv\Scripts\python.exe -m pip install pytest
.\.venv\Scripts\python.exe -m pytest -q        # identity helper tests
```

---

## 4. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| **Work IQ** not listed under *APIs my organization uses* | Service principal not provisioned | Step 1 |
| Connection sign-in fails with `AADSTS50011` (redirect mismatch) | Foundry's redirect URL not on the app | Step 4 — **Web** platform, exact URL |
| `AADSTS65001` / admin-approval screen during consent | Admin consent missing for `WorkIQAgent.Ask` | Step 2.5 |
| `AADSTS7000215` (invalid client secret) | Secret expired or mistyped | New secret in Step 2.3, update the connection |
| `oauth_consent_request` every time | Consent not completed, or the user closed the window too early | Finish sign-in until the confirmation page appears, then press Enter |
| 403 / authorization error calling the agent | User lacks a Foundry role on the project | Step 6 |
| Work IQ billing or licensing error | No Copilot Credits plan / spending policy, or missing licence | Section 2 |
| `Work IQ tools called: none` | Model answered without the tool | Ask a clearly work-data question; check the agent has the tool (Step 5) |
| Calls go to the A2A endpoint / `work_iq_preview` tool | Wrong tool or endpoint | Use the catalog **Work IQ MCP** tool with `…/mcp` |
| `ERROR: Run az login as a user` | `az login` is a service principal | Sign in as a user; Work IQ is delegated-only |

---

## 5. Security notes

- **Delegated only.** Work IQ doesn't support application-only auth; every call is as a real user, limited to
  that user's Microsoft 365 permissions and sensitivity labels.
- **One secret, stored in Foundry.** The OAuth client secret exists only in the Entra app and the Foundry
  project connection. Give it a short expiry and rotate it. To avoid secrets entirely, use the
  `AgentOnBehalfOfUser` design in [obo-poc-workiq](../obo-poc-workiq/README.md).
- **Least privilege.** One scope (`WorkIQAgent.Ask`), one tool (`ask`), approval required, and the client
  approves only `workiq.ask`. Users get **Foundry Agent Consumer**, not developer roles.
- **Consent links** are shown to the user only. Don't log or store them.
- **Cost and data boundary.** Work IQ calls consume Copilot Credits, and data may be processed outside the
  Azure compliance boundary under Microsoft 365 terms. Review this with your compliance owner.
- Global Administrator only for the one-time steps, activated just in time through PIM.

---

## 6. Cleanup

| Item | How |
|---|---|
| Prompt agent | Foundry → Agents → workiq-obo-agent → Delete (or `DELETE {project}/agents/workiq-obo-agent?api-version=v1`) |
| Work IQ MCP connection | Foundry → Tools → the connection → Delete (removes the stored secret and per-user tokens) |
| App registration | Entra → App registrations → workiq-obo-agent-oauth → Delete |
| Role assignments | Remove Foundry Agent Consumer assignments made in Step 6 |
| Work IQ service principal | Leave it — it's tenant-wide and other apps may use it |

---

## 7. References (Microsoft Learn)

- [Connect a Microsoft Foundry project to Work IQ](https://learn.microsoft.com/microsoft-365/copilot/extensibility/work-iq/mcp/quickstart/foundry) — Steps 2–5
- [Connect agents to Microsoft 365 with Work IQ (Foundry)](https://learn.microsoft.com/azure/foundry/agents/how-to/tools/work-iq) — MCP tool sample, roles, billing
- [Set up MCP server authentication — OAuth identity passthrough](https://learn.microsoft.com/azure/foundry/agents/how-to/mcp-authentication#oauth-identity-passthrough) — consent flow (Step 7), Foundry Agent Consumer
- [Enable your tenant for Work IQ](https://learn.microsoft.com/microsoft-365/copilot/extensibility/work-iq/enable-work-iq) — Step 1
- [Configure user delegation for tools](https://learn.microsoft.com/azure/foundry/agents/how-to/configure-user-delegation) — the no-secret `AgentOnBehalfOfUser` alternative

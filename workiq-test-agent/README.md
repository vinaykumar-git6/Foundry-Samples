# Work IQ Test Agent (Microsoft Agent Framework + Microsoft Foundry)

A deliberately tiny agent (one Python file) that:

1. Uses **Microsoft Agent Framework** (`agent-framework-core` 1.24.0, Python).
2. Gets its model (`gpt-5.2`) from your **Foundry** project
   `<foundry-account> / <foundry-project>` using **Entra ID** (no API keys — the account has local auth disabled).
3. Calls the **Work IQ MCP server** (`@microsoft/workiq`) as a tool. Work IQ signs in **as the user**
   (delegated permissions), so every Microsoft 365 lookup runs *on behalf of that user* and honors their
   M365 permissions and sensitivity labels.

See [ARCHITECTURE.md](./ARCHITECTURE.md) for the diagram and request flow.

| File | Purpose |
|---|---|
| [agent.py](./agent.py) | The whole agent (~100 lines) |
| [identity.py](./identity.py) | Pure helpers that read the user from the Azure token and Work IQ `/me`, and refuse mismatches |
| [test_identity.py](./test_identity.py) | Unit tests (pytest), including a regression test for the wrong-user bug |
| [.env.example](./.env.example) | Non-secret config: project endpoint, model deployment, Work IQ version/account. Copy to `.env` (gitignored) |
| [requirements.txt](./requirements.txt) | Pinned Python dependencies |

---

## Target Foundry resource

| Item | Value |
|---|---|
| Resource ID | `/subscriptions/<subscription-id>/resourceGroups/<resource-group>/providers/Microsoft.CognitiveServices/accounts/<foundry-account>` |
| Region | Sweden Central |
| Project | `<foundry-project>` |
| Project endpoint | `https://<foundry-account>.services.ai.azure.com/api/projects/<foundry-project>` |
| Model deployment | `gpt-5.2` (GlobalStandard) |
| Network | Public network access enabled, no IP/VNet rules |
| Auth | `disableLocalAuth=true` → Entra ID only |

---

## Prerequisites

| Requirement | Why | How to check |
|---|---|---|
| Python 3.10+ | Agent Framework | `python --version` (tested on 3.13) |
| Node.js 18+ (with `npx`) | Runs the Work IQ MCP server | `node --version` (tested on 26) |
| Azure CLI, signed in | Agent authenticates to Foundry with `AzureCliCredential` | `az account show` |
| **Foundry User** (Azure AI User) role on the Foundry project/account | Data-plane permission to call the model | `az role assignment list --assignee <your-object-id> --all` |
| **Microsoft 365 Copilot licence** for the M365 user | Work IQ requirement | M365 admin center |
| Tenant **admin consent** for the Work IQ CLI/MCP app | Work IQ needs admin-consented Graph permissions | See [Work IQ admin instructions](https://github.com/microsoft/work-iq/blob/main/ADMIN-INSTRUCTIONS.md) |

> **Identity rule:** the agent treats the `az login` user as *the signed-in user*. It passes that UPN to Work IQ
> (`--account`), then calls Work IQ `fetch /me` and **refuses to run** if Work IQ is acting as anyone else.
> To deliberately act for a different M365 account, set `WORKIQ_ACCOUNT` in `.env`.
>
> Why: Work IQ keeps its **own** token cache and a `defaultAccount` (see `npx -y @microsoft/workiq config show`).
> If the requested account isn't signed in, Work IQ **silently falls back to that default account**. Before this
> check existed, running as `admin@contoso.com` returned data for `user@contoso.com`.

---

## Step-by-step

### Step 1 — Inspect the Foundry resource

Confirm the project endpoint, model deployment and network/auth settings:

```powershell
$sub     = az account show --query id -o tsv
$account = '<foundry-account>'     # your Foundry (AIServices) account
$rg      = '<resource-group>'      # its resource group
az cognitiveservices account show -n $account -g $rg --subscription $sub `
  --query "{pna:properties.publicNetworkAccess, acls:properties.networkAcls, disableLocalAuth:properties.disableLocalAuth}"
az cognitiveservices account deployment list -n $account -g $rg --subscription $sub -o table
az rest --method get --url "https://management.azure.com/subscriptions/$sub/resourceGroups/$rg/providers/Microsoft.CognitiveServices/accounts/$account/projects?api-version=2025-06-01" `
  --query "value[].{name:name, endpoint:properties.endpoints.\"AI Foundry API\"}"
```

Result: public access, Entra-only, deployment `gpt-5.2`, one project.

### Step 2 — Check RBAC

The signed-in Azure user needs a data-plane role such as **Foundry User** (formerly *Azure AI User*) at the
project, account, resource-group or subscription scope:

```powershell
$oid = az ad signed-in-user show --query id -o tsv
az role assignment list --assignee $oid --all --query "[].{role:roleDefinitionName, scope:scope}" -o table
```

If missing, assign it at the narrowest scope (the Foundry account):

```powershell
az role assignment create --assignee $oid --role "Foundry User" `
  --scope /subscriptions/$sub/resourceGroups/$rg/providers/Microsoft.CognitiveServices/accounts/$account
```

### Step 3 — Create the Python environment

```powershell
cd workiq-test-agent
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

> ⚠️ Install `agent-framework-core` + `agent-framework-foundry`, **not** the `agent-framework` meta-package.
> The meta-package pulls `agent-framework-core[all]` (~30 integrations) and pip can spend 10+ minutes resolving it.

### Step 4 — Configure

Copy [.env.example](./.env.example) to `.env` (gitignored, contains no secrets) and fill it in:

```ini
FOUNDRY_PROJECT_ENDPOINT=https://<foundry-account>.services.ai.azure.com/api/projects/<foundry-project>
FOUNDRY_MODEL_DEPLOYMENT_NAME=gpt-5.2
WORKIQ_VERSION=1.0.1
WORKIQ_ACCOUNT=            # optional: M365 UPN to act for; empty = same user as `az login`
```

### Step 5 — Sign the same user in to Work IQ (one time)

Work IQ uses **delegated** auth and keeps its own token cache (never stored in this project). Sign in the
**same user as `az login`** (here `admin@contoso.com`):

```powershell
az account show --query user.name -o tsv                                    # -> admin@contoso.com
npx -y @microsoft/workiq@1.0.1 accept-eula
npx -y @microsoft/workiq@1.0.1 auth login --account admin@contoso.com      # browser sign-in
npx -y @microsoft/workiq@1.0.1 config show                                  # check defaultAccount
```

> ⚠️ `auth login` also changes Work IQ's **default account**, which other Work IQ users on this machine
> (e.g. the GitHub Copilot CLI Work IQ plugin) share. To switch back:
> `npx -y @microsoft/workiq@1.0.1 auth login --account user@contoso.com`.

For this to succeed, the user's tenant needs:
- a **Microsoft 365 Copilot licence** assigned to the user;
- **admin consent** for the Work IQ CLI app — see
  [ADMIN-INSTRUCTIONS](https://github.com/microsoft/work-iq/blob/main/ADMIN-INSTRUCTIONS.md).

If the existing Work IQ config has `isMSITTenant=true` (it was set for the Microsoft corporate tenant) and sign-in
to another tenant fails, try `npx -y @microsoft/workiq@1.0.1 config unset isMSITTenant` (not yet tested for other tenants).

### Step 6 — Verify identity + MCP connection (no model call)

```powershell
.\.venv\Scripts\python.exe agent.py --list-tools
```

Expected:

```text
Azure (Foundry) user : admin@contoso.com
Work IQ (M365) user  : admin@contoso.com
- retrieve, accept_eula, ask, list_agents, get_schema, search_paths, call_function, fetch
```

If Work IQ is still on another account, the agent stops (exit code 1) **before** any data is read:

```text
Azure (Foundry) user : admin@contoso.com
Work IQ (M365) user  : user@contoso.com
ERROR: Work IQ is acting as 'user@contoso.com', not the expected user 'admin@contoso.com'. ...
```

Only the **read-only** Work IQ tools are exposed. Work IQ also offers write tools (`do_action`, `create_entity`,
`update_entity`, `delete_entity` — e.g. send mail); [agent.py](./agent.py) filters them out with `allowed_tools`,
so this test agent can never send or change data.

### Step 7 — Run the agent

```powershell
az login   # if not already signed in
.\.venv\Scripts\python.exe agent.py "What meetings do I have this week? Just list subject and time."
```

Verified output (truncated):

```text
User: What meetings do I have this week? Just list subject and time.
Work IQ tools called: ['ask']
Agent: - Mon: **Project status review** — 3:00–4:00 PM
       - Tue: **Architecture sync** — 11:00–11:30 AM
       ...
```

`Work IQ tools called: ['ask']` proves the Foundry model chose to call the Work IQ MCP tool, and the answer
comes from the verified user's real M365 calendar. (The sample above was captured with
`WORKIQ_ACCOUNT=user@contoso.com`, i.e. an explicit override.)

### Step 8 — Run the unit tests

```powershell
.\.venv\Scripts\python.exe -m pip install pytest
.\.venv\Scripts\python.exe -m pytest -q        # 9 passed
```

---

## How the code works

```python
azure_user = upn_from_access_token(await credential.get_token(FOUNDRY_SCOPE))  # 1. who is signed in (az login)
expected   = os.getenv("WORKIQ_ACCOUNT") or azure_user
workiq = MCPStdioTool(name="workiq", command=npx,
                      args=["-y", "@microsoft/workiq@1.0.1", "mcp", "--account", expected],
                      allowed_tools=READ_ONLY_TOOLS)                       # 2. Work IQ MCP over stdio
check_same_user(expected, upn_from_workiq_me(await workiq.call_tool("fetch", entityUrls=["/me"])))  # 3. fail closed
client = FoundryChatClient(project_endpoint=..., model="gpt-5.2", credential=credential)  # 4. Foundry model
agent  = Agent(client=client, instructions=INSTRUCTIONS, tools=[workiq])  # 5. MAF agent
result = await agent.run(prompt)                                          # 6. model -> tool call -> answer
```

Agent Framework handles the tool loop: the model returns a function call, MAF executes it against the MCP
server, sends the result back to the model, and returns the final answer.

---

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `ERROR: Work IQ is acting as 'X', not the expected user 'Y'` | Work IQ has no saved sign-in for Y and fell back to its default account X. Run Step 5 for Y, or set `WORKIQ_ACCOUNT=X` if X is intended. |
| `Could not determine the signed-in user` | `az login` is a service principal or managed identity, so there's no user UPN. Set `WORKIQ_ACCOUNT`. |
| `UnicodeEncodeError: 'charmap' codec` | Windows console is cp1252. Already handled by `sys.stdout.reconfigure(encoding="utf-8")`. |
| `401/403` from Foundry | Run `az login` with an account that has **Foundry User** on the resource. |
| `PublicNetworkAccessDisabled` / timeouts | Foundry network was locked down — run from inside the VNet. |
| Work IQ consent / `AADSTS65001` | Tenant admin must grant consent — see [ADMIN-INSTRUCTIONS](https://github.com/microsoft/work-iq/blob/main/ADMIN-INSTRUCTIONS.md). |
| Work IQ asks to accept EULA | `npx -y @microsoft/workiq@1.0.1 accept-eula` (the agent can also call `accept_eula`). |
| `Function fetch failed` in logs | The model tried a raw Graph path; MAF returns the error to the model, which retries. Instructions steer it to `ask`. |
| `MCPDeprecationWarning: ping is removed` | Harmless MCP SDK warning; suppressed in `agent.py`. |

## Next steps (optional)

- **Host it in Foundry:** for a server-side agent, use the Foundry **Work IQ tool** (`work_iq_preview`) via a
  `RemoteA2A` project connection with a BYO Entra app and OAuth2 (OBO) — see
  [Work IQ tool for Foundry agents](https://learn.microsoft.com/azure/foundry/agents/how-to/tools/work-iq).
  This local version is the simplest way to test the pattern first.
- **Allow writes:** add the write tools back to `allowed_tools` with `approval_mode="always_require"` so a human
  approves every send/update.

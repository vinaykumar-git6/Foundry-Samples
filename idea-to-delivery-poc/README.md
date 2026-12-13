# Idea-to-Delivery prototype

A small prototype of the agentic flow discussed with a customer's data team: a business user describes an idea, an
intake agent turns it into a structured requirement, and agents find the right Unity Catalog data, propose an
architecture against approved patterns (challenging them where outdated), write a Jira backlog and hand a build
request to the coding agents. A product owner and an architect approve at two human gates.

- **Orchestration:** a Microsoft Agent Framework workflow, run **durably** on Durable Task Scheduler through the
  Durable Task extension for Agent Framework, following Microsoft's
  [`09_workflow_hitl`](https://github.com/microsoft/agent-framework-durable-extension/tree/main/python/samples/09_workflow_hitl)
  sample. Runs can wait days at a gate, survive crashes and redeploys, and failed steps can be rewound.
- **Hosting:** two Azure Container Apps from one image: a stateless API and a durable worker, each with its own
  managed identity (no keys).

See [ARCHITECTURE.md](ARCHITECTURE.md) for the design, the hosting setup and what is mocked.

```text
intake chat -> [PO gate] -> data discovery -> architecture -> [architect gate] -> Jira backlog -> handoff
```

## What is real vs. mocked

| Real | Mocked (local files) |
|---|---|
| Microsoft Foundry model calls (Microsoft Agent Framework) | Unity Catalog metadata and grants - `data/unity_catalog.json` |
| Durable workflow on Durable Task Scheduler (emulator locally), human gates | Confluence architecture patterns - `data/patterns/*.md` |
| Microsoft Learn MCP server for current guidance | Jira - generates REST v3 payloads into `jira-issues.json` |
| Azure Container Apps hosting, Blob Storage artifacts | Teams - `cli.py` in the terminal |

## Prerequisites

- Python 3.13, [uv](https://docs.astral.sh/uv/), Azure CLI, Docker (for the Durable Task Scheduler emulator)
- A Microsoft Foundry project with a chat model deployment
- `az login` as a user with the **Azure AI User** role on the Foundry account (local runs)
- To deploy: Owner, or Contributor + User Access Administrator, on the subscription (the deployment registers the
  `Microsoft.DurableTask` provider and creates a resource group and role assignments, including one on the
  existing Foundry account)

## Run locally

```powershell
cd idea-to-delivery-poc
uv venv .venv --python 3.13
uv pip install --python .venv\Scripts\python.exe -r requirements-dev.txt
# Corporate network blocking PyPI? Set this first:
#   $env:UV_DEFAULT_INDEX = 'https://packagefeedproxy.microsoft.io/pypi/simple/'
Copy-Item .env.example .env   # then set FOUNDRY_PROJECT_ENDPOINT and FOUNDRY_MODEL_DEPLOYMENT_NAME
az login

# Durable Task Scheduler emulator (task hubs must be declared up front; dashboard at http://localhost:8082).
# Pinned to the digest this prototype was tested with.
docker run -d --name dts-emulator -p 8080:8080 -p 8082:8082 -e DTS_TASK_HUB_NAMES=idea2delivery,i2dtest mcr.microsoft.com/dts/dts-emulator@sha256:82ceb7df2fdfc2e22b0013c7b87b7a8e443bcd220d4fb37c32ced8ee23438719

# Terminal 1 - the durable worker (runs the workflow and calls the models)
.venv\Scripts\python.exe worker.py

# Terminal 2 - the API
.venv\Scripts\python.exe -m uvicorn app:app --port 8000

# Terminal 3 - chat as a business user, then act as PO and architect at the gates
.venv\Scripts\python.exe cli.py new --user ops.analyst@example.com
.venv\Scripts\python.exe cli.py resume <run_id>          # continue a paused run
.venv\Scripts\python.exe cli.py artifact <run_id> architecture.md
```

Try: *"I'm in Operations and want a report on NPS by route, whether delays explain it, and the revenue at risk."*
The ops analyst cannot read finance data, so revenue is reported as a **data gap**, not silently used. Run the
same idea as `finance.analyst@example.com` to see the difference.

To see durability: stop the worker (Ctrl+C) while a run waits at a gate, answer the gate, then start the worker
again. The run continues from where it was.

## Deploy to Azure Container Apps

```powershell
az login; az account set --subscription <subscription>
./deploy.ps1 -WhatIfOnly      # preview: creates nothing
./deploy.ps1                  # deploy (re-runnable); prints the API URL and the Durable Task dashboard URL
.venv\Scripts\python.exe cli.py --url https://<api-fqdn> new --user ops.analyst@example.com
```

`deploy.ps1` reads the Foundry settings from `.env` and finds the Foundry account and region. It then:

1. Registers the `Microsoft.DurableTask` provider if needed and deploys [infra/main.bicep](infra/main.bicep).
   This creates the resource group `rg-idea2dlv` with:
   - a container registry
   - a Durable Task Scheduler (Consumption) with task hub `idea2delivery`
   - a storage account with shared keys disabled
   - two managed identities
   - Log Analytics
   - the Container Apps environment
2. Builds one image in the registry. The tag is a hash of the source, so an unchanged app isn't rebuilt.
   Use `-LocalDockerBuild` if registry builds aren't allowed.
3. Deploys `ca-idea2dlv-api` and `ca-idea2dlv-worker` and waits for `/healthz`. It then starts a smoke run and
   waits for the first human request, which proves the API, scheduler, worker and Blob Storage are wired up
   without calling the model.

The API accepts calls only from the IP ranges in `-AllowedIpRanges`. The default is your current public IP,
which the script looks up via api.ipify.org.

To remove everything:

1. Delete the role assignment on the Foundry account first. Deleting the identity would otherwise leave an
   orphaned assignment behind:
   `az role assignment delete --assignee (az identity show -g rg-idea2dlv -n id-idea2dlv-worker --query principalId -o tsv) --scope <foundry-account-resource-id>`
2. Then delete the resource group: `az group delete -n rg-idea2dlv`.

## API

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/runs` `{"requester"}` | Start a request (202 with `Location` and `Retry-After`). |
| `GET` | `/runs/{run_id}` | Status (`running`, `waiting_for_input`, `completed` or `failed`), stage, pending requests, artifacts. |
| `POST` | `/runs/{run_id}/responses` | Answer a pending request: `{"request_id", "answer"}`, or `{"request_id", "decision": "approve\|rework\|reject", "comment"}`. Each request can be answered once. |
| `POST` | `/runs/{run_id}/retry` | Rewind a failed run: the failed step runs again; completed steps are not repeated. |
| `GET` | `/runs/{run_id}/artifacts/{name}` | `architecture.md`, `jira-issues.json`, `handoff-<track>.md` |
| `GET` | `/healthz` | Health probe |

Run state and history live in Durable Task Scheduler (use its dashboard to inspect a run). Artifacts live in
`runs/<run_id>/` locally, or the `runs` blob container on Azure.

## Configuration (`.env` locally, container env vars on Azure)

| Variable | Default | Purpose |
|---|---|---|
| `FOUNDRY_PROJECT_ENDPOINT` | - | Foundry project endpoint (worker only) |
| `FOUNDRY_MODEL_DEPLOYMENT_NAME` | - | Model deployment (tested with `gpt-5.2`) |
| `DTS_ENDPOINT` | `http://localhost:8080` | Durable Task Scheduler endpoint. `http://` means emulator (no auth) |
| `DTS_TASKHUB` | `idea2delivery` | Task hub dedicated to this app (must not be `default`) |
| `USE_MS_LEARN` | `true` | Architecture agent searches Microsoft Learn via MCP |
| `JIRA_PROJECT_KEY` | `DATA` | Key used in the generated Jira payloads |
| `AUTO_APPROVE_GATES` | empty | e.g. `product_owner,architect`. Skipped only when the stage has no findings |
| `ARTIFACTS_DIR` | `./runs` | Local artifact folder |
| `AZURE_CLIENT_ID` | empty | Managed identity client ID (set by Bicep). Empty means `az login` |
| `RUNS_STORAGE_ACCOUNT_URL` / `RUNS_STORAGE_CONTAINER` | empty / `runs` | Artifacts in Blob Storage (set by Bicep) |

## Tests

```powershell
.venv\Scripts\python.exe -m pytest -q
```

No Azure access needed.

- `test_workflow.py` runs the real workflow graph in-process with fake agents. It covers the happy path, rework
  and rejection at both gates, auto-approve being blocked by a deviation, and intake giving up after the turn
  limit.
- `test_service.py` and `test_api.py` test the API contract against a fake workflow client. They cover the status
  mapping, delivering each answer only once, input validation, rewind, artifact access, and the async-reply
  headers.
- `test_durable.py` runs the real Durable Task worker and client against the emulator. It covers a full run
  that survives a worker restart, and rewinding a failed step. It's skipped when the emulator isn't running.

## Project layout

```text
app.py                       API (Container App "api"): workflow client, no workflow code runs here
worker.py                    Durable worker (Container App "worker"): runs the workflow
cli.py                       terminal client for the API
idea2delivery/
  workflow.py                Agent Framework workflow: executors, gates, graph
  hosting.py                 wiring: durable worker and workflow client for Durable Task Scheduler
  service.py                 API-side run lifecycle: start, status, answers, rewind
  storage.py                 artifact store: Blob Storage on Azure, folder locally
  settings.py                environment settings and identities
  agents.py                  the 4 Foundry agents and their instructions
  models.py                  typed contracts (requirement, data plan, architecture, backlog, run state)
  policy.py                  pure guardrails: checklist, data access, architecture checks, gate policy, routing
  systems.py                 mock Unity Catalog, pattern library, Jira payloads
  handoff.py                 gate summaries, build requests, architecture markdown
data/                        mock catalog and architecture patterns (fictional)
infra/                       Bicep: main.bicep (subscription scope) + modules
Dockerfile                   one image for both apps: digest-pinned base, hash-locked deps, non-root
deploy.ps1                   idempotent deploy: provider -> infra -> image -> apps -> health + smoke run
tests/                       pytest suite
```

To refresh `requirements.lock` after changing `requirements.txt`, run:
`uv pip compile requirements.txt --generate-hashes --python-version 3.13 --python-platform x86_64-manylinux_2_28 -o requirements.lock`.
On the corporate feed, then remove the `md5` hash lines.

Pin `durabletask` and `durabletask-azuremanaged` to the same versions for the API and the worker. Don't point a new
version at an existing task hub that has unfinished runs. See the
[package upgrade notes](https://github.com/microsoft/agent-framework-durable-extension/tree/main/python/packages/durabletask).

## Next steps

See [ARCHITECTURE.md](ARCHITECTURE.md) section 9. The main ones:

1. Real Unity Catalog through Unity AI Gateway, on behalf of the user.
2. Entra ID authentication, then Teams with Adaptive Card approvals.
3. Idempotent Jira writes.
4. Retries with backoff for model calls.
5. Tracing.
6. A GitHub Actions pipeline using OIDC.

# Architecture

## 1. Problem

Business users raise data/report ideas faster than the data team can shape them. A product owner spends most of
their time turning a one-line ask ("an NPS report") into real requirements, finding the right data, agreeing an
architecture and writing Jira stories - before any coding agent can start.

Goal: an agentic **idea-to-delivery** flow that does this shaping work, keeps humans in control at clear gates,
enforces Unity Catalog permissions for the requesting user, and hands a precise build request to the existing
coding agents.

This is a **long-running workflow with short steps**: a request lives for days (mostly waiting for people), while
each automated step takes seconds to a minute or two. That is the case Microsoft recommends durable execution for
([Durable Task for AI agents](https://learn.microsoft.com/azure/durable-task/sdks/durable-task-for-ai-agents)).

## 2. Design principles

| Principle | How it shows up |
|---|---|
| Agent Framework workflow, deterministic graph | Orchestration is a Microsoft Agent Framework `Workflow` ([workflow.py](idea2delivery/workflow.py)). The graph and gates are code; LLM agents only do the work inside a stage. |
| Durable execution | The workflow runs on **Durable Task Scheduler** through the [Durable Task extension for Agent Framework](https://learn.microsoft.com/azure/durable-task/sdks/durable-agents-microsoft-agent-framework), following the [`09_workflow_hitl`](https://github.com/microsoft/agent-framework-durable-extension/tree/main/python/samples/09_workflow_hitl) sample: every step is checkpointed, runs survive crashes and redeploys, failed steps can be rewound. |
| Human in the loop via `request_info` | Intake chat, PO gate and architect gate are workflow requests. The run waits (no compute used) until the API delivers the answer as a durable external event. |
| Separate API and worker | Stateless API ([app.py](app.py)) and durable worker ([worker.py](worker.py)) run as separate Container Apps and scale independently ([background jobs guidance](https://learn.microsoft.com/azure/architecture/best-practices/background-jobs)). |
| Idempotent steps | Steps can run more than once (activity retries). Artifacts are overwrites; human replies are delivered once (create-only reply markers). A real Jira client must create issues idempotently. |
| Structured contracts | Every agent returns a typed Pydantic model ([models.py](idea2delivery/models.py)). Human requests are plain JSON, so the API never unpickles scheduler data. |
| Never trust LLM output for governance | Data assets are re-checked against catalog permissions; architecture deviations are flagged in code ([policy.py](idea2delivery/policy.py)). Findings block auto-approval. |
| Identity-based auth, least privilege | Two managed identities, no keys. Only the worker can call Foundry; storage shared keys are disabled. |

## 3. Target architecture (what the prototype grows into)

```mermaid
flowchart LR
    U["Business user"] -->|chat| T["Microsoft Teams"]
    T --> API["Idea-to-Delivery API<br/>Azure Container Apps"]
    API <--> DTS[("Durable Task Scheduler<br/>workflow state + history")]
    DTS <--> W["Durable worker<br/>Agent Framework workflow"]
    W --> IA["Intake agent"]
    W --> DA["Data discovery agent"]
    DA --> GW["Unity AI Gateway"]
    GW -->|on behalf of user| UC[("Unity Catalog<br/>tables, metric views, ABAC")]
    W --> AA["Architecture agent"]
    AA --> CF[("Confluence<br/>approved patterns")]
    AA --> ML["Microsoft Learn MCP<br/>latest guidance"]
    W --> BA["Backlog agent"]
    BA --> J[("Jira<br/>epic + stories")]
    W --> H["Handoff"]
    H --> DE["Data engineering<br/>coding agents"]
    H --> SE["Software engineering<br/>coding agents"]
    H --> BI["Power BI agent"]
    API -.->|"PO / architect approvals<br/>(Adaptive Cards)"| T
    IA & DA & AA & BA -.-> F["Microsoft Foundry models"]
```

## 4. Workflow

```mermaid
flowchart LR
    S(["StartRun"]) --> ST["start"] --> I["intake<br/>(request_info: user reply)"]
    I --> PO{{"product_owner gate<br/>(request_info: decision)"}}
    PO -->|approve| D["data_discovery"]
    PO -->|rework| I
    PO -->|reject| X(["rejected"])
    D --> A["architecture"]
    A --> AG{{"architect gate<br/>(request_info: decision)"}}
    AG -->|approve| B["backlog"]
    AG -->|rework + comment| A
    AG -->|reject| X
    B --> H["handoff"] --> OK(["done"])
```

- Each box is an `Executor`. On the worker, `DurableAIAgentWorker.configure_workflow` registers each executor
  as a **durable activity** and the graph as a **durable orchestration** (`dafx-idea2delivery`).
- Run data (`RunState`) lives in workflow shared state as JSON and is mirrored to `state.json` in Blob Storage
  for the API. Messages between executors carry only the run id.
- Activities run each call in a fresh event loop, so the agents open their Foundry client and credential per call
  ([agents.py](idea2delivery/agents.py)); long-lived async clients would hang across loops.
- A gate auto-approves only when listed in `AUTO_APPROVE_GATES` **and** its stage produced no findings.

## 5. Run lifecycle across the API, scheduler and worker

```mermaid
sequenceDiagram
    participant C as Client (cli.py / Teams)
    participant API as API app
    participant DTS as Durable Task Scheduler
    participant W as Worker app
    participant B as Blob Storage
    C->>API: POST /runs
    API->>DTS: start_workflow(run_id)
    API-->>C: 202 + Location + Retry-After
    DTS->>W: activity: start, intake
    W->>B: state.json
    W-->>DTS: request_info (user prompt)
    C->>API: GET /runs/{id}
    API->>DTS: status + pending requests
    API-->>C: waiting_for_input + prompt
    C->>API: POST /runs/{id}/responses
    API->>B: create-once reply marker
    API->>DTS: send_hitl_response (external event)
    DTS->>W: activity: intake reply -> model call
    Note over DTS,W: Worker crash or redeploy here: the scheduler<br/>replays history and re-runs only the unfinished step
```

## 6. Hosting on Azure Container Apps

```mermaid
flowchart LR
    C["Client<br/>(cli.py, later Teams)"] -->|HTTPS, IP allow-list| API["ca-idea2dlv-api<br/>FastAPI, 1-3 replicas<br/>id-idea2dlv-api"]
    API -->|Durable Task Data Contributor| DTS[("Durable Task Scheduler<br/>Consumption, task hub idea2delivery")]
    WK["ca-idea2dlv-worker<br/>python worker.py, no ingress<br/>id-idea2dlv-worker"] -->|Durable Task Worker| DTS
    API -->|Blob Data Contributor| ST[("Storage 'runs'<br/>state.json, artifacts, reply markers")]
    WK -->|Blob Data Contributor| ST
    WK -->|Azure AI User| F["Existing Foundry account"]
    WK -->|HTTPS| ML["Microsoft Learn MCP"]
    API & WK -->|AcrPull| ACR[("Container Registry")]
    API & WK --> LA["Log Analytics"]
```

| Concern | Prototype choice |
|---|---|
| Compute | One image, two Container Apps (Consumption profile): API (0.25 vCPU, 1-3 replicas) and worker (0.5 vCPU, 1 replica; more replicas share work safely). |
| Durable state | Durable Task Scheduler, Consumption SKU, dedicated task hub `idea2delivery` (`isolated_v2` deployment mode). Dashboard URL is a deployment output. |
| API | `POST /runs`, `GET /runs/{id}`, `POST /runs/{id}/responses`, `POST /runs/{id}/retry` (rewind), `GET /runs/{id}/artifacts/{name}`. 202 responses carry `Location` and `Retry-After` ([Asynchronous Request-Reply](https://learn.microsoft.com/azure/architecture/patterns/async-request-reply)). |
| Identity | API identity: Durable Task Data Contributor (task hub), Blob Data Contributor, AcrPull. Worker identity: Durable Task Worker (task hub), Blob Data Contributor, AcrPull, Azure AI User (Foundry). |
| Network | API: public HTTPS restricted to an IP allow-list (no end-user auth yet; `X-MS-CLIENT-PRINCIPAL-NAME` is honoured when Container Apps authentication is enabled). Worker: no ingress. Scheduler: Entra ID auth on every call. |
| Image | `python:3.13-slim` pinned by digest, hash-locked dependencies, non-root user. |
| IaC | [infra/main.bicep](infra/main.bicep) (subscription scope) deployed by [deploy.ps1](deploy.ps1), which ends with a smoke run through API -> scheduler -> worker -> Blob. |

## 7. Guardrails

1. **Intake checklist** - intake ends only when all required fields are filled and the user confirms
   (code-checked, not model-claimed). After 12 turns it stops and lists the missing fields for the product owner.
2. **Data access** - the discovery agent only sees search results the requester can read; anything else the model
   names is removed by `enforce_data_access` and recorded as a gap / access request.
3. **Architecture** - claiming an unknown pattern, deviating without rationale, deviating at all, or a diagram
   that won't render becomes a finding the architect sees. Findings block auto-approval.
4. **Handoff** - coding agents get only permission-checked assets, must work via PR with human review, never
   deploy to production, and must test every acceptance criterion.
5. **Read-only enterprise access** - the prototype never writes to Unity Catalog, Confluence or Jira.

## 8. How the earlier review findings are addressed

| Finding (Architecture Center review) | Now |
|---|---|
| No automatic recovery after a crash; runs could be lost or stuck | Durable Task Scheduler replays the run and re-runs only the unfinished step. Tested: worker stopped while a run waits at a gate, reply sent, new worker completes the run. |
| API and background work in one process, one replica | Separate API and worker apps; the API is stateless and scales out. |
| Steps not safe to re-run | Artifacts are idempotent overwrites; replies are delivered once. Real Jira integration must use idempotency keys (noted in code). |
| Manual retry only | `POST /runs/{id}/retry` rewinds a failed run; completed steps are not repeated (tested). |
| 202 without `Location` / `Retry-After` | Added. |

## 9. Prototype limits and next steps

| Limit | Next step |
|---|---|
| IP allow-list instead of user auth; requester passed in the body | Container Apps authentication with Entra ID, then the Teams channel (Microsoft 365 Agents SDK) with Adaptive Card approvals. |
| Mock Unity Catalog, Confluence and Jira | Databricks managed MCP through Unity AI Gateway on behalf of the user; Confluence and Jira APIs with idempotent writes. |
| No automatic retry policy on activities | Add retry with backoff for model calls inside the stage (rewind is available for anything that still fails). |
| Worker fixed at 1 replica | Scale rule on task hub backlog when volume grows. |
| Logs only | OpenTelemetry tracing to Application Insights / Foundry (plus the Durable Task dashboard); evaluation set per agent. |
| Script deployment | GitHub Actions: validate on PR, what-if, then deploy via OIDC behind an approval environment. |

## 10. Open questions for the customer teams

- Where do the existing architecture and coding agents run (Foundry, Databricks, elsewhere), and what is their
  trigger contract (API, A2A, GitHub issue)?
- Unity AI Gateway: which identity flow (OBO vs. agent identity) does Databricks expect from a Foundry agent?
- Which Jira project / issue types, and who owns approval in Jira vs. Teams?
- Should "software engineering" requests branch to a different architecture agent?

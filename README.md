# Foundry Samples

Proofs of concept for **Microsoft Foundry** agents, **MCP** (Model Context Protocol) servers secured with
**Microsoft Entra ID** and published through **Azure API Management**, plus a few supporting experiments. Each folder
is self-contained, with its own README, setup and cleanup scripts, and tests.

| Folder | What it shows |
|---|---|
| [afg-customer-mcp](./afg-customer-mcp) | Local **Microsoft Agent Framework** agent and web portal for an external app whose users have no Microsoft account. The app authenticates with a certificate (client credentials) to an APIM MCP server built from a REST API. APIM swaps the token for its managed identity's token, and the Container App validates it in code. Includes a SoapUI project, a token-flow simulation and a [customer guide for AKS-hosted APIs](./afg-customer-mcp/docs/CUSTOMER-GUIDE-AKS-MCP-APIM.md). |
| [obo-poc-sa](./obo-poc-sa) | Foundry agent → APIM → Azure MCP Server → Azure Storage, **on behalf of the signed-in user** end to end, with an animated simulation. |
| [oracle-mcp-apim](./oracle-mcp-apim) | Setup guide for an **Oracle MCP server** used by Copilot Studio, routed through the **Citadel AI Gateway (APIM)** with **Entra ID SSO**. APIM validates the Entra token, then gets an Oracle token for the same user through the existing SAML SSO trust (OBO → SAML → SAML 2.0 bearer grant). Includes APIM policies, a passthrough bridge, a customer-shareable [Entra setup guide](./oracle-mcp-apim/ENTRA-SETUP.md) with a Word copy, and an offline [simulation](./oracle-mcp-apim/simulation/playground.html). |
| [obo-poc](./obo-poc) | Foundry agent calling an APIM-secured Microsoft Learn MCP server with the project managed identity; on-behalf-of variant in `1-obo`. |
| [learn-mcp-agent](./learn-mcp-agent) | Foundry agent using its own **agent identity** JWT to call a protected Learn MCP server in APIM, with a SoapUI project and simulation. |
| [obo-poc-workiq](./obo-poc-workiq) | Foundry agent → Work IQ MCP as the signed-in user (on-behalf-of). |
| [workiq-obo-agent](./workiq-obo-agent) | Foundry prompt agent with the Work IQ MCP tool (Foundry Tools). |
| [workiq-test-agent](./workiq-test-agent) | Agent Framework + Foundry agent using Work IQ, with a same-user safety check. |
| [hosted-agent-eval-pipeline](./hosted-agent-eval-pipeline) | Hosted agent with an evaluation pipeline. |
| [idea-to-delivery-poc](./idea-to-delivery-poc) | Agentic "idea to delivery" prototype for a data platform team. |
| [uv-sync-corp.ps1](./uv-sync-corp.ps1) | `uv sync --frozen` equivalent for networks where public PyPI is blocked. |

Upstream samples: <https://github.com/microsoft-foundry/foundry-samples> (not vendored here).

## Architecture simulation skill

Use [arch-simulation](.github/skills/arch-simulation/SKILL.md) to create colorful,
interactive, offline architecture playgrounds from a diagram or project folder.
It supports cloud, hybrid, event-driven, data, AI/agent and other architectures
through an evidence-backed JSON model and a dependency-free HTML renderer.
See [usage and the runnable example](.github/skills/arch-simulation/README.md).
Open the [generated offline demo](simulation/architecture-playground.html) to try
parallel event flows, ingress rejection and a bounded subscriber retry.

## Built On + Thanks

### Pattern inspiration

- The [OBO request playground](obo-poc-sa/simulation/playground.html), inspired
  by [Azure AI Gateway Labs, Lab 00](https://azure.github.io/aigateway/labs/00-how-ai-gateway-works/),
  informs the reusable architecture simulation skill's scenarios, animated hops,
  trace and inspector. Theme tokens are adapted from the in-repository playground.
  See [NOTICE.md](NOTICE.md) for provenance and refresh rules.

## Configuration and secrets

- **No secrets are stored in this repository.** Clients use certificates (from Azure Key Vault) or managed identities;
  scripts get tokens at runtime from your `az login` session.
- **Subscription:** scripts use `AZURE_SUBSCRIPTION_ID` if it is set, otherwise the subscription of your current
  `az login`. Documentation shows `<subscription-id>` where a value is needed.
- **Environment values stay out of Git.** Tenant ID, resource names and groups, endpoints/hostnames, app and object
  IDs, and the names of the objects a sample creates live only in gitignored local files: `config.local.ps1`,
  `*.local.sh`, `*.local.json`, `*.local.xml`, and `.env`.
- **Each project commits an example or template** with `<placeholder>` (or empty) values: `config.local.example.ps1`,
  `<name>.local.example.sh`, `.env.example`, or the tracked JSON/XML/SoapUI file itself. Copy it to the local name
  (for example `config.local.example.ps1` → `config.local.ps1`, `.env.example` → `.env`, `<name>.json` →
  `<name>.local.json`) and fill in your values before running a sample. Scripts stop with a clear message if the
  local file is missing.
- READMEs, architecture docs and simulations show placeholders such as `<tenant-id>`, `<foundry-account>` or
  `<apim-name>` instead of real values.
- Local state written by setup scripts (`.*-state.json`, `.azure/`), virtual environments, build output and
  certificates are excluded by [.gitignore](./.gitignore).

# Azure MCP Server with on-behalf-of (OBO) authentication

This folder is a copy of Microsoft's official azd template
[Azure-Samples/azmcp-obo-template](https://github.com/Azure-Samples/azmcp-obo-template)
at commit `fd07d5d2419965fba910d78ee3a264275bbb938b` (MIT license, see [LICENSE.md](LICENSE.md)).
It is documented on Microsoft Learn:
[Deploy Azure MCP Server with on-behalf-of authentication](https://learn.microsoft.com/azure/developer/azure-mcp-server/how-to/deploy-remote-mcp-server-on-behalf-of).

Changes made for obo-poc-sa (nothing else was modified):

| File | Change | Why |
|---|---|---|
| `infra/modules/aca-infrastructure.bicep` | Image `azure-mcp:latest` → `azure-mcp:3.0.0@sha256:7928ff32…` | `latest` currently points to a 4.0.0 beta; a pinned, stable image keeps the demo reproducible |
| `infra/main.parameters.json` | Container Apps name and app display names come from azd env values `ACA_NAME`, `ENTRA_APP_SERVER_DISPLAY_NAME`, `ENTRA_APP_CLIENT_DISPLAY_NAME`, set by [../1-deploy-mcp-server.ps1](../1-deploy-mcp-server.ps1) from `config.local.ps1` | No environment-specific names in the repository; easy to find and clean up |
| `infra/modules/network.bicep` (new) | VNet (`aca` delegated subnet, `private-endpoints` subnet) + `privatelink.blob` DNS zone | Tenant policy disables storage public network access; Blob must be reached privately |
| `infra/modules/aca-infrastructure.bicep` | Optional VNet integration (`infrastructureSubnetId`); optional `--dangerously-disable-ssrf-protections-by-namespace` per namespace | Private endpoints resolve to private IPs, which Azure MCP Server blocks by default |
| `infra/main.bicep` | Wires the network module; app/environment renamed `<aca-name>-pe` / `<aca-name>-vnet-env` (VNet is immutable on an environment); SSRF override for `storage` only; outputs for the private endpoint script | As above |
| `infra/main.bicep`, `infra/main.parameters.json`, `infra/modules/aca-infrastructure.bicep` | New `mcpIngressAllowedIpRanges` (azd env `MCP_INGRESS_ALLOWED_IPS`) → Container App `ipSecurityRestrictions` | The server is published through API Management; only APIM's IP may reach the ingress |

The API Management side (backend, `mcp`-type API, policy) is created by [../config.ps1](../config.ps1)
`Publish-ApimMcpServer`, not here: the APIM instance is in another resource group, and `azd down` deletes
every resource group a deployment touches.

What the template deploys: Azure MCP Server on Azure Container Apps with only the read-only `storage` tools,
started with `--outgoing-auth-strategy UseOnBehalfOf`, a server app registration exposing `Mcp.Tools.ReadWrite`,
and a managed identity used as the server app's federated credential (no client secret).
Deploy it with [../1-deploy-mcp-server.ps1](../1-deploy-mcp-server.ps1) - see the main [README](../README.md)
and [ENTRA-SETUP.md](../ENTRA-SETUP.md).

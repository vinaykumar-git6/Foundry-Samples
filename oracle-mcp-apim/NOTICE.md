# Attribution and provenance

## Pattern inspiration

| Source | Adaptation | Referenced on | License / ownership | Consumer | Refresh rule |
|---|---|---|---|---|---|
| [Azure/api-management-policy-snippets: Request OAuth2 access token from SAP using AAD JWT token](https://github.com/Azure/api-management-policy-snippets/blob/master/examples/Request%20OAuth2%20access%20token%20from%20SAP%20using%20AAD%20JWT%20token.xml) | Same token-exchange chain: user-assigned managed identity as client assertion, Entra on-behalf-of with SAML output, SAML 2.0 bearer grant, per-user cache. The Oracle policy is original; no snippet code is copied. | 2026-12-21 | MIT, Microsoft | [apim/oracle-mcp-entra-policy.xml](apim/oracle-mcp-entra-policy.xml) | Revisit if the snippet changes its exchange or caching guidance |
| [Azure-Samples/ai-hub-gateway-solution-accelerator (Citadel Governance Hub)](https://github.com/Azure-Samples/ai-hub-gateway-solution-accelerator) | `mcp-existing` publish-contract asset shape and the `mcp-usage` / `raise-alert-events` fragment names, referenced as documented; no files copied. | 2026-12-21 | MIT, Microsoft | [README.md](README.md) section 5.4, both policies | Re-check when the hub's publish-contract schema or fragment names change |
| [obo-poc-sa](../obo-poc-sa/README.md) | Entra validation, protected-resource metadata and `WWW-Authenticate` pattern for MCP servers in APIM. | 2026-12-21 | Same repository; existing authors retain ownership | [apim/oracle-mcp-entra-policy.xml](apim/oracle-mcp-entra-policy.xml) | Keep in step with obo-poc-sa's validated policy |

## Generated assets

| Asset | Generator | Provenance |
|---|---|---|
| [simulation/playground.html](simulation/playground.html) | [arch-simulation](../.github/skills/arch-simulation/README.md) renderer and template, from [simulation/architecture.model.json](simulation/architecture.model.json) | Template provenance and refresh rules: [arch-simulation NOTICE](../.github/skills/arch-simulation/NOTICE.md) |
| [Oracle-MCP-Entra-Setup-Guide.docx](Oracle-MCP-Entra-Setup-Guide.docx) | [tools/md-to-docx.js](tools/md-to-docx.js), from [ENTRA-SETUP.md](ENTRA-SETUP.md) | Built with the [docx](https://www.npmjs.com/package/docx) npm package (MIT), used as a library; no content copied |
| [entra-setup-overview.png](entra-setup-overview.png), [target-architecture.png](target-architecture.png) | [mermaid-cli](https://github.com/mermaid-js/mermaid-cli) (MIT), from [tools/entra-setup-overview.mmd](tools/entra-setup-overview.mmd) and the [README](README.md) section 2 diagram | Original diagrams |

# Copy to config.local.ps1 (gitignored) and fill in your values. Dot-sourced by config.ps1.

# Microsoft Entra tenant ID (GUID).
$TenantId           = '<tenant-id>'
# Foundry account (resource) name, from https://<foundry-account>.services.ai.azure.com.
$FoundryAccount     = '<foundry-account>'
# Foundry project name inside that account.
$FoundryProjectName = '<foundry-project>'
# Resource group of the Foundry account.
$ResourceGroup      = '<resource-group>'

# URL of the JWT-protected MCP server in API Management, e.g. https://<apim-name>.azure-api.net/learn-mcp/api/mcp.
$McpServerUrl       = '<apim-gateway-url>/learn-mcp/api/mcp'
# Client ID of the Entra app registration that represents the MCP API (the token audience).
$McpApiAppId        = '<mcp-app-id>'

# Name of the Foundry prompt agent that setup.ps1 creates.
$AgentName          = '<agent-name>'
# Name of the project connection (AgenticIdentityToken) that setup.ps1 creates.
$ConnectionName     = '<connection-name>'

# Client ID of the existing public client app used by the SoapUI project (soapui/setup-obo-client.ps1).
$SoapUiClientAppId  = '<client-app-id>'

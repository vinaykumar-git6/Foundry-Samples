# Environment values for obo-poc-sa. Copy this file to config.local.ps1 (gitignored) and fill in your values.
# config.ps1 dot-sources config.local.ps1. Nothing here is secret. The subscription comes from
# $env:AZURE_SUBSCRIPTION_ID or the current `az login`.

# --- Existing resources ----------------------------------------------------------------------------
$TenantId             = '<tenant-id>'               # Entra tenant ID (GUID)
$Location             = 'swedencentral'             # Azure region for the resources this sample creates
$FoundryProject       = '<foundry-project-endpoint>' # https://<foundry-account>.services.ai.azure.com/api/projects/<foundry-project>
$FoundryResourceGroup = '<foundry-resource-group>'  # resource group of the Foundry account
$ModelDeployment      = 'gpt-5.2'                   # model deployment name in the Foundry project
# Existing API Management instance (MCP-capable tier) that publishes the MCP server. Only the backend, API and
# policy named below are created in it; nothing else in that resource group is changed.
$ApimResourceGroup    = '<apim-resource-group>'     # resource group of the APIM instance
$ApimName             = '<apim-name>'               # APIM instance name

# --- Names of the objects the scripts create ---------------------------------------------------------
$ResourceGroup        = '<resource-group>'          # new resource group for the MCP server and demo storage
$AzdEnvName           = '<azd-env-name>'            # azd environment name in ./mcp-server
$AcaName              = '<aca-name>'                # Container Apps name prefix (<aca-name>-pe, -vnet-env, -vnet, ...)
$McpServerAppDisplayName = '<mcp-server-app-name>'  # display name of the MCP server app registration
$McpClientAppDisplayName = '<template-client-app-name>' # display name of the template's (unused) client app
$StorageAccountPrefix = '<storage-prefix>'          # demo storage account name prefix (lowercase letters/digits, max 14)
$AgentName            = '<agent-name>'              # Foundry agent name
$ConnectionName       = '<connection-name>'         # Foundry project connection name
$ClientAppName        = '<client-app-name>'         # display name of the client app registration (browser UI / client.py)
$ApimApiName          = '<apim-api-name>'           # MCP server API in APIM; also its base path
$ApimApiDisplayName   = '<apim-api-display-name>'   # display name of that API
$ApimBackendName      = '<apim-backend-name>'       # APIM backend pointing at the Container App

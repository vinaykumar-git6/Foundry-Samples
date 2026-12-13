# Environment values for afg-customer-mcp. Copy this file to config.local.ps1 (gitignored) and fill in your values.
# config.ps1 dot-sources config.local.ps1; the subscription comes from $env:AZURE_SUBSCRIPTION_ID or `az account show`.

# --- Existing resources ----------------------------------------------------------------------------
$TenantId             = '<tenant-id>'                # Microsoft Entra tenant ID (GUID)
$FoundryResourceGroup = '<foundry-resource-group>'   # resource group of the existing Foundry (AI Services) account
$FoundryAccount       = '<foundry-account>'          # existing Foundry account; only the model deployment is added
$ApimResourceGroup    = '<apim-resource-group>'      # resource group of the existing API Management instance
$ApimName             = '<apim-name>'                # existing API Management instance (system-assigned identity on)

# --- Names of the objects this project creates -----------------------------------------------------
$ResourceGroup        = '<resource-group>'           # new resource group (registry, Key Vault, Container Apps)
$ContainerEnvName     = '<container-env-name>'       # Container Apps environment
$ContainerAppName     = '<container-app-name>'       # Container App running the mock Customer API
$KeyVaultNamePrefix   = '<kv-prefix>-'               # Key Vault name = prefix + 8-char hash (max 24 chars total)
$AcrNamePrefix        = '<acrprefix>'                # Container Registry name = prefix + 8-char hash (alphanumeric only)
$ApiAppName           = '<api-app-name>'             # Entra app: the backend Customer API (app role)
$McpAppName           = '<mcp-app-name>'             # Entra app: the MCP server in APIM (app role for clients)
$ClientAppName        = '<client-app-name>'          # Entra app: the external agent / portal (confidential, certificate)
$ClientCertName       = '<client-cert-name>'         # certificate (client credential) generated inside Key Vault
$ApimBackendName      = '<apim-backend-name>'        # APIM backend pointing at the Container App
$ApimRestApiName      = '<apim-rest-api-name>'       # REST API in APIM (also its URL path)
$ApimMcpName          = '<apim-mcp-name>'            # MCP server in APIM (also its URL path)
$Tags                 = 'project=<project-tag>'      # tag put on every resource this project creates

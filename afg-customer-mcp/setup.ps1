#Requires -Version 7
<#
  afg-customer-mcp: end-to-end, idempotent setup (safe to re-run).

    0. Context    - checks, local Python venv, resource group, Key Vault (RBAC mode).
    1. Entra ID   - three app registrations (names from config.local.ps1):
                      $ApiAppName    (backend)  app role Customers.Read.All -> API Management managed identity
                      $McpAppName    (MCP)      app role Mcp.Customers.Read -> client app
                      $ClientAppName            confidential client, certificate credential generated in Key Vault
                    No user sign-in anywhere: the client's users have no Microsoft identity.
    2. Foundry    - gpt-5.4 deployment + 'Cognitive Services OpenAI User' for the client app.
    3. Container  - ACR (cloud build), Container Apps environment and the Customer API app,
                    ingress restricted to API Management's outbound IPs.
    4. APIM       - backend, REST API (OpenAPI), MCP server exposing its operations as tools, both policies.
    5. Client     - .afg-state.json (IDs/URLs only), client certificate into the Windows user store (for SoapUI,
                    private key not exportable), gitignored SoapUI copy soapui/*.local.xml with the properties.

  Prerequisites: PowerShell 7, Azure CLI signed in to the tenant (az login --tenant <id>) as a user who can create
  app registrations and grant admin consent (app role assignments), Contributor + User Access Administrator (or
  RBAC Administrator) on the subscription. Python 3.11+.
#>
param([switch]$SkipBuild)
. "$PSScriptRoot/config.ps1"

Write-Step '0. Azure context, local Python environment, resource group, Key Vault'
Invoke-Native az account set --subscription $SubscriptionId | Out-Null
$account = Invoke-AzJson account show --query '{tenantId:tenantId, user:user.name}'
if ($account.tenantId -ne $TenantId) { throw "Azure CLI is signed in to tenant $($account.tenantId); run: az login --tenant $TenantId" }
$me = Invoke-AzJson ad signed-in-user show --query '{id:id, upn:userPrincipalName}'
Write-Host "  operator: $($me.upn) (setup only; the application itself never signs a user in)"
$venvPython = @((Join-Path $Root '.venv/Scripts/python.exe'), (Join-Path $Root '.venv/bin/python')) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $venvPython) {
    Invoke-Native python -m venv (Join-Path $Root '.venv') | Out-Null
    $venvPython = @((Join-Path $Root '.venv/Scripts/python.exe'), (Join-Path $Root '.venv/bin/python')) | Where-Object { Test-Path $_ } | Select-Object -First 1
}
Invoke-Native $venvPython -m pip install -q -r (Join-Path $Root 'agent/requirements.txt') -r (Join-Path $Root 'customer-api/requirements.txt') | Out-Null

Invoke-Native az group create -n $ResourceGroup -l $Location --tags $Tags -o none | Out-Null
$suffix = -join ([Security.Cryptography.SHA256]::HashData([Text.Encoding]::UTF8.GetBytes("$SubscriptionId/$ResourceGroup"))[0..3] | ForEach-Object { $_.ToString('x2') })
$kvName = "$KeyVaultNamePrefix$suffix"
if (-not @(Invoke-AzJson keyvault list -g $ResourceGroup --query "[?name=='$kvName'].name").Count) {
    if (@(Invoke-AzJson keyvault list-deleted --query "[?name=='$kvName'].name").Count) {
        Invoke-Native az keyvault recover -n $kvName -o none | Out-Null
    }
    else {
        Invoke-Native az keyvault create -n $kvName -g $ResourceGroup -l $Location --enable-rbac-authorization true `
            --retention-days 7 --public-network-access Enabled --default-action Allow --tags $Tags $KeyVaultExemptTag -o none | Out-Null
    }
}
$kv = Invoke-AzJson keyvault show -n $kvName --query '{id:id, uri:properties.vaultUri, pna:properties.publicNetworkAccess, acl:properties.networkAcls.defaultAction}'
# Idempotent: re-apply the exemption tag (merge, other tags kept) and public access if policy or a person changed them.
Invoke-Native az tag update --resource-id $kv.id --operation Merge --tags $Tags $KeyVaultExemptTag -o none | Out-Null
if ($kv.pna -ne 'Enabled' -or ($kv.acl -and $kv.acl -ne 'Allow')) {
    Invoke-Native az keyvault update -n $kvName -g $ResourceGroup --public-network-access Enabled --default-action Allow -o none | Out-Null
}
Write-Host "  Key Vault $kvName tagged $KeyVaultExemptTag, public network access Enabled"
foreach ($kvRole in 'Key Vault Certificates Officer', 'Key Vault Secrets User') {
    if (-not @(Invoke-AzJson role assignment list --assignee $me.id --scope $kv.id --role $kvRole --query '[].id').Count) {
        Invoke-Native az role assignment create --assignee-object-id $me.id --assignee-principal-type User --role $kvRole --scope $kv.id -o none | Out-Null
    }
}
Write-Host "  Key Vault $kvName (RBAC): operator -> Certificates Officer, Secrets User"

$apim = Invoke-AzJson apim show -g $ApimResourceGroup -n $ApimName --query '{gw:gatewayUrl, principalId:identity.principalId, ips:publicIpAddresses}'
if (-not $apim.principalId) { throw "API Management $ApimName has no system-assigned managed identity. Enable it first." }
$apimMiAppId = Invoke-Native az ad sp show --id $apim.principalId --query appId -o tsv

# ------------------------------------------------------------------------------------------------
Write-Step '1a. Entra ID: Customer API app registration (app role for API Management)'
$api = Confirm-App $ApiAppName
$current = Invoke-AzJson rest --method get --url "https://graph.microsoft.com/v1.0/applications/$($api.ObjectId)?`$select=appRoles"
$apiRoleId = Get-StableId $current.appRoles $ApiRoleValue
Invoke-AzRest -Method patch -Url "https://graph.microsoft.com/v1.0/applications/$($api.ObjectId)" -Body @{
    identifierUris = @("api://$($api.AppId)")
    api            = @{ requestedAccessTokenVersion = 2 }
    appRoles       = @(@{
            id = $apiRoleId; value = $ApiRoleValue; isEnabled = $true; allowedMemberTypes = @('Application')
            displayName = 'Read customers (app-only)'; description = 'Allows the calling application to read customer data.'
        })
} | Out-Null
Set-SpAssignmentRequired $api.SpId            # only principals holding the role can get a token for the API
$result = Grant-AppRole -PrincipalId $apim.principalId -ResourceSpId $api.SpId -AppRoleId $apiRoleId
Write-Host "  APIM managed identity ($apimMiAppId) -> $ApiRoleValue : $result"

Write-Step '1b. Entra ID: MCP server app registration (app role for client applications)'
$mcp = Confirm-App $McpAppName
$current = Invoke-AzJson rest --method get --url "https://graph.microsoft.com/v1.0/applications/$($mcp.ObjectId)?`$select=appRoles"
$mcpRoleId = Get-StableId $current.appRoles $McpRoleValue
Invoke-AzRest -Method patch -Url "https://graph.microsoft.com/v1.0/applications/$($mcp.ObjectId)" -Body @{
    identifierUris = @("api://$($mcp.AppId)")
    api            = @{ requestedAccessTokenVersion = 2 }
    appRoles       = @(@{
            id = $mcpRoleId; value = $McpRoleValue; isEnabled = $true; allowedMemberTypes = @('Application')
            displayName = 'Call the AFG Customer MCP server (app-only)'
            description = 'Allows the client application to call the customer tools of the AFG Customer MCP server.'
        })
} | Out-Null
Set-SpAssignmentRequired $mcp.SpId
Write-Host "  app role $McpRoleValue on api://$($mcp.AppId)"

Write-Step '1c. Entra ID: client app registration (confidential client, certificate from Key Vault)'
$client = Confirm-App $ClientAppName
Invoke-AzRest -Method patch -Url "https://graph.microsoft.com/v1.0/applications/$($client.ObjectId)" -Body @{
    isFallbackPublicClient = $false
    publicClient           = @{ redirectUris = @() }
    requiredResourceAccess = @(@{ resourceAppId = $mcp.AppId; resourceAccess = @(@{ id = $mcpRoleId; type = 'Role' }) })
} | Out-Null
# Admin consent for an application permission = app role assignment to the client's service principal.
$result = Grant-AppRole -PrincipalId $client.SpId -ResourceSpId $mcp.SpId -AppRoleId $mcpRoleId
Write-Host "  $ClientAppName -> $McpRoleValue (admin consent): $result"

$cert = $null
foreach ($attempt in 1..12) {   # Key Vault data-plane RBAC can take a minute to apply after the role assignment
    try {
        $cert = Invoke-AzJson keyvault certificate list --vault-name $kvName --query "[?name=='$ClientCertName'] | [0].id"
        break
    }
    catch { if ($attempt -eq 12) { throw }; Start-Sleep -Seconds 10 }
}
if (-not $cert) {
    $policy = Invoke-AzJson keyvault certificate get-default-policy
    $policy.x509CertificateProperties.subject = "CN=$ClientAppName"
    $policy.x509CertificateProperties.validityInMonths = 12
    $policy.keyProperties.keySize = 2048
    $policyFile = [IO.Path]::GetTempFileName()
    try {
        $policy | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $policyFile -Encoding utf8NoBOM
        Invoke-Native az keyvault certificate create --vault-name $kvName -n $ClientCertName --policy "@$policyFile" -o none | Out-Null
    }
    finally { Remove-Item -LiteralPath $policyFile -ErrorAction SilentlyContinue }
    Write-Host "  generated certificate $ClientCertName in Key Vault (private key never leaves the vault via this script)"
}
$certInfo = Invoke-AzJson keyvault certificate show --vault-name $kvName -n $ClientCertName --query '{thumb:x509ThumbprintHex, exp:attributes.expires}'
$thumbB64 = [Convert]::ToBase64String([Convert]::FromHexString($certInfo.thumb))
$keyIds = @(Invoke-AzJson ad app credential list --id $client.AppId --cert --query '[].customKeyIdentifier')
if ($keyIds -notcontains $thumbB64) {
    Invoke-Native az ad app credential reset --id $client.AppId --keyvault $kvName --cert $ClientCertName --append -o none | Out-Null
    Write-Host "  uploaded public certificate $($certInfo.thumb) to $ClientAppName"
}
else { Write-Host "  certificate $($certInfo.thumb) registered on $ClientAppName (expires $($certInfo.exp))" }

# ------------------------------------------------------------------------------------------------
Write-Step "2. Foundry: model deployment $ModelDeployment on $FoundryAccount"
$foundry = Invoke-AzJson cognitiveservices account show -g $FoundryResourceGroup -n $FoundryAccount --query '{id:id, host:properties.customSubDomainName}'
$deployments = @(Invoke-AzJson cognitiveservices account deployment list -g $FoundryResourceGroup -n $FoundryAccount --query '[].name')
if ($deployments -notcontains $ModelDeployment) {
    Invoke-Native az cognitiveservices account deployment create -g $FoundryResourceGroup -n $FoundryAccount `
        --deployment-name $ModelDeployment --model-name $ModelName --model-version $ModelVersion --model-format OpenAI `
        --sku-name GlobalStandard --sku-capacity $ModelCapacityK -o none | Out-Null
    Write-Host "  deployed $ModelName ($ModelVersion), GlobalStandard ${ModelCapacityK}K TPM"
}
else { Write-Host "  deployment $ModelDeployment exists" }
$role = 'Cognitive Services OpenAI User'
if (-not @(Invoke-AzJson role assignment list --assignee $client.SpId --scope $foundry.id --role $role --query '[].id').Count) {
    Invoke-Native az role assignment create --assignee-object-id $client.SpId --assignee-principal-type ServicePrincipal `
        --role $role --scope $foundry.id -o none | Out-Null
}
Write-Host "  $ClientAppName -> $role on $FoundryAccount"

# ------------------------------------------------------------------------------------------------
Write-Step '3. Container: registry, image, Container Apps'
$acrName = "$AcrNamePrefix$suffix"
if (-not @(Invoke-AzJson acr list -g $ResourceGroup --query "[?name=='$acrName'].name").Count) {
    Invoke-Native az acr create -g $ResourceGroup -n $acrName -l $Location --sku Basic --admin-enabled false --tags $Tags -o none | Out-Null
}
$sourceDir = Join-Path $Root 'customer-api'
$sourceFiles = @('Dockerfile', 'requirements.txt') + @(Get-ChildItem (Join-Path $sourceDir 'app') -Filter *.py | ForEach-Object { "app/$($_.Name)" }) | Sort-Object
$hashInput = ($sourceFiles | ForEach-Object { (Get-FileHash -Algorithm SHA256 (Join-Path $sourceDir $_)).Hash }) -join ''
$tag = 'v' + (-join ([Security.Cryptography.SHA256]::HashData([Text.Encoding]::UTF8.GetBytes($hashInput))[0..5] | ForEach-Object { $_.ToString('x2') }))
$image = "$acrName.azurecr.io/customer-api:$tag"
$existingTags = @()
try { $existingTags = @(Invoke-AzJson acr repository show-tags -n $acrName --repository customer-api) } catch { $existingTags = @() }
if ($SkipBuild -or $existingTags -contains $tag) { Write-Host "  image $image already built" }
else {
    Write-Host "  building $image in ACR (cloud build)..."
    Invoke-Native az acr build -r $acrName -t "customer-api:$tag" $sourceDir --no-logs -o none | Out-Null
}

$envState = Invoke-AzJson containerapp env list -g $ResourceGroup --query "[?name=='$ContainerEnvName'] | [0].{state:properties.provisioningState, location:location}"
if ($envState -and $envState.state -eq 'Failed') {
    Write-Host "  removing failed environment $ContainerEnvName ($($envState.location))"
    Invoke-Native az containerapp env delete -n $ContainerEnvName -g $ResourceGroup --yes -o none | Out-Null
    $envState = $null
}
if (-not $envState) {
    foreach ($region in $ContainerLocations) {
        Write-Host "  creating Container Apps environment in $region (a few minutes)..."
        try {
            Invoke-Native az containerapp env create -n $ContainerEnvName -g $ResourceGroup -l $region --tags $Tags -o none | Out-Null
            $state = Invoke-Native az containerapp env show -n $ContainerEnvName -g $ResourceGroup --query properties.provisioningState -o tsv
            if ($state -eq 'Succeeded') { break }
            throw "provisioning state $state"
        }
        catch {
            Write-Host "  $region unavailable: $(($_.Exception.Message -split "`n" | Select-Object -Last 1).Trim())" -ForegroundColor Yellow
            if (@(Invoke-AzJson containerapp env list -g $ResourceGroup --query "[?name=='$ContainerEnvName'].name").Count) {
                Invoke-Native az containerapp env delete -n $ContainerEnvName -g $ResourceGroup --yes -o none | Out-Null
            }
            if ($region -eq $ContainerLocations[-1]) { throw "No region in `$ContainerLocations could create the Container Apps environment." }
        }
    }
}
$envVars = @("ENTRA_TENANT_ID=$TenantId", "ENTRA_API_APP_ID=$($api.AppId)", "ALLOWED_CALLER_APP_IDS=$apimMiAppId", "REQUIRED_ROLE=$ApiRoleValue")
if (-not @(Invoke-AzJson containerapp list -g $ResourceGroup --query "[?name=='$ContainerAppName'].name").Count) {
    Invoke-Native az containerapp create -n $ContainerAppName -g $ResourceGroup --environment $ContainerEnvName `
        --image $image --registry-server "$acrName.azurecr.io" --registry-identity system `
        --ingress external --target-port 8000 --transport auto --min-replicas 1 --max-replicas 2 `
        --cpu 0.25 --memory 0.5Gi --env-vars @envVars --tags $Tags -o none | Out-Null
}
else {
    Invoke-Native az containerapp update -n $ContainerAppName -g $ResourceGroup --image $image --set-env-vars @envVars -o none | Out-Null
}
# Network: only API Management's outbound IPs may reach the app (the JWT check in code is the second layer).
$i = 0
foreach ($ip in @($apim.ips)) {
    $i++
    Invoke-Native az containerapp ingress access-restriction set -n $ContainerAppName -g $ResourceGroup `
        --rule-name "apim-$i" --ip-address "$ip/32" --action Allow --description "API Management $ApimName" -o none | Out-Null
}
$fqdn = Invoke-Native az containerapp show -n $ContainerAppName -g $ResourceGroup --query properties.configuration.ingress.fqdn -o tsv
Write-Host "  https://$fqdn (ingress allowed only from: $(@($apim.ips) -join ', '))"

# ------------------------------------------------------------------------------------------------
Write-Step '4. API Management: backend, REST API, MCP server, policies'
$v = "api-version=$ApimApiVersion"
Invoke-AzRest -Method put -Url "$(Get-ApimArmUrl "/backends/$ApimBackendName")?$v" -Body @{
    properties = @{ url = "https://$fqdn"; protocol = 'http'; description = 'AFG mock Customer API (Azure Container Apps)' }
} | Out-Null

$openApi = Invoke-Native $venvPython -c "import json,sys; sys.path.insert(0, r'$sourceDir'); from app.main import app; print(json.dumps(app.openapi()))"
Invoke-AzRest -Method put -Url "$(Get-ApimArmUrl "/apis/$ApimRestApiName")?$v" -Body @{
    properties = @{
        format = 'openapi+json'; value = ($openApi -join ''); path = $ApimRestApiName; protocols = @('https')
        displayName = 'AFG Customer API'; subscriptionRequired = $false; serviceUrl = "https://$fqdn"
    }
} | Out-Null
$operations = @()
foreach ($attempt in 1..10) {
    $operations = @((Invoke-AzJson rest --method get --url "$(Get-ApimArmUrl "/apis/$ApimRestApiName/operations")?$v").value)
    if ($operations.Count -ge 2) { break }
    Start-Sleep -Seconds 3
}
if ($operations.Count -lt 2) { throw "OpenAPI import did not create the expected operations on $ApimRestApiName." }
Invoke-AzRest -Method patch -Url "$(Get-ApimArmUrl "/apis/$ApimRestApiName")?$v" -Body @{ properties = @{ subscriptionRequired = $false } } | Out-Null

$policyValues = @{
    TENANT_ID = $TenantId; CLIENT_APP_ID = $client.AppId; MCP_APP_ID = $mcp.AppId; MCP_ROLE = $McpRoleValue
    API_APP_ID = $api.AppId; API_ROLE = $ApiRoleValue; BACKEND_ID = $ApimBackendName; API_PATH = $ApimRestApiName
    CALLS_PER_MINUTE = $ApimCallsPerMinutePerClient
}
Set-ApimPolicy -ApiName $ApimRestApiName -TemplateFile 'apim/api-policy.xml' -Values $policyValues

Invoke-AzRest -Method put -Url "$(Get-ApimArmUrl "/apis/$ApimMcpName")?$v" -Body @{
    properties = @{
        type = 'mcp'; displayName = 'AFG Customer MCP'; path = $ApimMcpName; protocols = @('https'); subscriptionRequired = $false
        description = 'Customer lookup tools (search-customers, get-customer) exposed from the AFG Customer API.'
        mcpTools = @($operations | ForEach-Object { @{ name = $_.name; operationId = $_.id; description = $_.properties.description } })
    }
} | Out-Null
Set-ApimPolicy -ApiName $ApimMcpName -TemplateFile 'apim/mcp-policy.xml' -Values $policyValues
$mcpUrl = "$($apim.gw)/$ApimMcpName/mcp"
Write-Host "  MCP server: $mcpUrl  tools: $(($operations | ForEach-Object name) -join ', ')"

# ------------------------------------------------------------------------------------------------
Write-Step '5. Client side: state file, certificate for SoapUI, SoapUI project'
Save-State @{
    tenantId = $TenantId; clientAppId = $client.AppId; mcpAppId = $mcp.AppId; apiAppId = $api.AppId
    apimManagedIdentityAppId = $apimMiAppId; mcpResource = "api://$($mcp.AppId)"; mcpRole = $McpRoleValue
    mcpServerUrl = $mcpUrl; apimGatewayUrl = $apim.gw
    foundryEndpoint = "https://$($foundry.host).openai.azure.com/"; modelDeployment = $ModelDeployment
    keyVaultUrl = $kv.uri; clientCertName = $ClientCertName; clientCertThumbprint = $certInfo.thumb
    containerAppUrl = "https://$fqdn"; acrName = $acrName; image = $image
}
Write-Host "  wrote $StateFile"

if ($IsWindows) {
    if (-not (Test-Path "Cert:\CurrentUser\My\$($certInfo.thumb)")) {
        # In memory only: Key Vault -> Windows user certificate store, private key marked NOT exportable.
        $pfx = [Convert]::FromBase64String((Invoke-Native az keyvault secret show --vault-name $kvName -n $ClientCertName --query value -o tsv))
        try {
            $flags = [Security.Cryptography.X509Certificates.X509KeyStorageFlags]'UserKeySet, PersistKeySet'
            $x509 = [Security.Cryptography.X509Certificates.X509Certificate2]::new($pfx, [string]$null, $flags)
            $store = [Security.Cryptography.X509Certificates.X509Store]::new('My', 'CurrentUser')
            $store.Open('ReadWrite'); $store.Add($x509); $store.Close()
        }
        finally { [Array]::Clear($pfx, 0, $pfx.Length); Remove-Variable pfx }
        Write-Host "  installed $($certInfo.thumb) in Cert:\CurrentUser\My (non-exportable key, used by SoapUI)"
    }
    else { Write-Host "  certificate $($certInfo.thumb) already in Cert:\CurrentUser\My" }
}
Set-SoapUiProperties @{
    TenantId = $TenantId; ClientId = $client.AppId; McpAppId = $mcp.AppId; McpRole = $McpRoleValue
    ClientCertThumbprint = $certInfo.thumb; ApimGatewayUrl = $apim.gw; McpApiPath = $ApimMcpName; ContainerAppUrl = "https://$fqdn"
}
Write-Host "  wrote $SoapUiLocalProject (gitignored; open this copy in SoapUI)"
Write-Host "`nDone. Verify with ./verify.ps1, then run: .venv\Scripts\python agent\app.py" -ForegroundColor Green
